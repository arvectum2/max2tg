"use strict";
// Hosted synthetic browser acceptance only. No MAX, passwords, session
// export, public CDP port or flags disabling the Chromium sandbox.
const assert = require("node:assert/strict");
const {spawn,execFileSync} = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const {once} = require("node:events");
const {setTimeout:delay} = require("node:timers/promises");
const {createRelay}=require("./browser-window-relay");
const {loadFixture}=require("./browser-bound-preview");

class Browser {
    constructor(profile,chrome) {
        this.seq=0;this.pending=new Map();this.buffer="";this.diagnostic="";this.exitResult=null;this.receivedBytes=0;
        this.child=spawn(chrome,[
            "--headless","--remote-debugging-pipe","--no-first-run",
            "--no-default-browser-check","--disable-background-networking",
            "--disable-component-update","--disable-sync","--disable-gpu",
            "--window-size=800,600","--user-data-dir="+profile,"about:blank"
        ],{stdio:["ignore","ignore","pipe","pipe","pipe"],env:process.env});
        this.exited=new Promise(resolve=>{
            this.child.once("exit",(code,signal)=>{this.exitResult={code,signal};resolve(this.exitResult)});
            this.child.once("error",()=>{this.exitResult={code:null,signal:"spawn-error"};resolve(this.exitResult)});
        });
        this.child.stderr.on("data",b=>{this.diagnostic=(this.diagnostic+b).slice(-1800)});
        this.child.stdio[4].setEncoding("utf8");
        this.child.stdio[4].on("error",()=>{});
        this.child.stdio[4].on("data",chunk=>{
            this.receivedBytes+=Buffer.byteLength(chunk);
            this.buffer+=chunk;
            assert(this.buffer.length<8*1024*1024,"bounded synthetic CDP frame");
            let end;
            while((end=this.buffer.indexOf("\0"))>=0){
                const data=JSON.parse(this.buffer.slice(0,end));this.buffer=this.buffer.slice(end+1);
                const p=this.pending.get(data.id);
                if(p){this.pending.delete(data.id);clearTimeout(p.timer);data.error?p.reject(Error("Synthetic CDP failure")):p.resolve(data.result)}
            }
        });
        this.child.stdio[3].on("error",()=>{});
        this.exited.then(()=>{
            for(const p of this.pending.values()){clearTimeout(p.timer);p.reject(Error("Browser exited"))}
            this.pending.clear();
        });
    }
    call(method,params={},sessionId,timeout=5000) {
        if(this.exitResult)return Promise.reject(Error("Browser exited: "+JSON.stringify(this.exitResult)));
        const id=++this.seq;
        return new Promise((resolve,reject)=>{
            const timer=setTimeout(()=>{this.pending.delete(id);reject(Error("Synthetic CDP timeout: "+method))},timeout);
            this.pending.set(id,{resolve,reject,timer});
            this.child.stdio[3].write(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})})+"\0");
        });
    }
    async page() {
        const {targetId}=await this.call("Target.createTarget",{url:"about:blank"});
        const {sessionId}=await this.call("Target.attachToTarget",{targetId,flatten:true});
        return {
            call:(m,p)=>this.call(m,p,sessionId),
            evaluate:async expression=>(await this.call("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true},sessionId)).result.value
        };
    }
    async close() {
        try {await this.call("Browser.close")} catch {}
        const result=await Promise.race([this.exited,delay(5000).then(()=>null)]);
        if(result===null){this.child.kill("SIGKILL");await this.exited;throw Error("Browser did not close: "+this.diagnostic)}
        assert.equal(result.code,0,"browser exit: "+this.diagnostic);
    }
}
async function waitFor(check) {
    for(let i=0;i<50;i++){const value=await check();if(value)return value;await delay(100)}
    throw Error("Synthetic page readiness timeout");
}
async function visit(page,url,expected) {
    await page.call("Page.navigate",{url});
    await waitFor(async()=>await page.evaluate("location.href")===url &&
        await page.evaluate("document.readyState")==="complete" &&
        await page.evaluate(expected));
}
async function main() {
    assert(process.platform==="linux" && process.getuid()!==0);
    assert.deepEqual(Object.keys(os.networkInterfaces()).filter(k=>k!=="lo"),[]);
    assert.equal(execFileSync("ip",["route","show"],{encoding:"utf8"}).trim(),"");
    assert.equal(execFileSync("ip",["-6","route","show","default"],{encoding:"utf8"}).trim(),"");
    const chrome=process.argv[2];assert(path.isAbsolute(chrome));
    const root=fs.mkdtempSync(path.join(os.tmpdir(),"m2tg-browser-"));
    fs.chmodSync(root,0o700);
    const relay=createRelay();
    const bound=process.env.M2TG_SYNTHETIC_PREVIEW_CONFIG?loadFixture(process.env.M2TG_SYNTHETIC_PREVIEW_CONFIG):null;
    const server=http.createServer(async(req,res)=>{
        try {
            if(await relay.handle(req,res))return;
            if(bound&&await bound.preview.handle(req,res))return;
        }catch{res.destroy();return}
        if(req.url!=="/"){res.writeHead(404);res.end();return}
        res.writeHead(200,{"Content-Type":"text/html","Cache-Control":"no-store"});
        res.end('<!doctype html><title>Synthetic window</title><button id="test" style="position:absolute;left:20px;top:20px;width:200px;height:60px">Synthetic action</button><script>document.getElementById("test").onclick=()=>localStorage.setItem("marker","fixture-only")</script>');
    });
    server.listen(0,"127.0.0.1");await once(server,"listening");
    const url="http://127.0.0.1:"+server.address().port+"/";
    async function session(name,first,source=null){
        const profile=path.join(root,name);fs.mkdirSync(profile,{mode:0o700});
        const browser=new Browser(profile,chrome);
        let primary;
        try {
            console.log("BROWSER START",name);
            const version=await browser.call("Browser.getVersion",{},undefined,20000);assert(version.product.includes("Chrome"));
            console.log("BROWSER PROTOCOL PASS",name,version.product);
            const page=await browser.page();
            await visit(page,"chrome://sandbox/","document.body && document.body.innerText.includes('sandboxed')");
            const sandbox=await page.evaluate("document.body.innerText");
            assert(/You are adequately sandboxed/i.test(sandbox),"Chromium sandbox not verified");
            console.log("BROWSER SANDBOX PASS",name);
            await visit(page,url,"document.title === 'Synthetic window'");
            assert.equal(await page.evaluate("localStorage.getItem('marker')"),null);
            if(first){
                for(const type of ["mousePressed","mouseReleased"]){
                    await page.call("Input.dispatchMouseEvent",{type,x:60,y:45,button:"left",clickCount:1});
                }
                await waitFor(async()=>await page.evaluate("localStorage.getItem('marker')")==="fixture-only");
            }
            const frame=await page.call("Page.captureScreenshot",{format:"png"});
            assert(Buffer.from(frame.data,"base64").subarray(0,8).equals(Buffer.from([137,80,78,71,13,10,26,10])));
            console.log("SYNTHETIC SANDBOXED WINDOW PASS",name);
            if(first){
                await page.evaluate("localStorage.removeItem('marker')");
                const relayPath=relay.publish(Buffer.from(frame.data,"base64"),async(x,y)=>{
                    for(const type of ["mousePressed","mouseReleased"])
                        await page.call("Input.dispatchMouseEvent",{type,x,y,button:"left",clickCount:1});
                    await waitFor(async()=>await page.evaluate("localStorage.getItem('marker')")==="fixture-only");
                });
                try{await session("second",false,{relayPath,page,frame:Buffer.from(frame.data,"base64")})}
                finally{relay.close()}
            }else{
                assert(source);
                const viewerUrl=new URL(source.relayPath,url).href;
                await visit(page,viewerUrl,"document.getElementById('frame')?.naturalWidth > 0");
                const dimensions=await page.evaluate("(()=>{const i=document.getElementById('frame');const r=i.getBoundingClientRect();return {x:Math.round(r.left+60*r.width/i.naturalWidth),y:Math.round(r.top+45*r.height/i.naturalHeight),width:i.naturalWidth,height:i.naturalHeight}})()");
                assert(dimensions.width>220&&dimensions.height>80);
                for(const type of ["mousePressed","mouseReleased"])
                    await page.call("Input.dispatchMouseEvent",{type,x:dimensions.x,y:dimensions.y,button:"left",clickCount:1});
                await waitFor(async()=>await page.evaluate("document.getElementById('status').textContent")==="Synthetic click confirmed");
                assert.equal(await source.page.evaluate("localStorage.getItem('marker')"),"fixture-only");
                assert.equal(await page.evaluate("localStorage.getItem('marker')"),null);
                const replay=await page.evaluate("fetch('./click',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({x:60,y:45})}).then(r=>r.status)");
                assert.equal(replay,403);
                console.log("CROSS-PROFILE PNG DISPLAY AND ONE-USE SYNTHETIC CLICK PASS");
                async function readBound(proof,grant,display=false){
                    return page.evaluate(`(async()=>{
                        const r=await fetch("/fixture-bound-frame",{method:"POST",credentials:"omit",cache:"no-store",
                            redirect:"error",headers:{"Content-Type":"application/json"},
                            body:JSON.stringify(${JSON.stringify({grant,initData:proof})})});
                        if(r.ok&&${display}){
                            if(r.headers.get("content-type")!=="image/png")throw Error("Unexpected image");
                            const img=document.getElementById("bound-frame");
                            img.src=URL.createObjectURL(await r.blob());
                            await img.decode();
                            return img.naturalWidth>220&&img.naturalHeight>80?200:500;
                        }
                        return r.status;
                    })()`);
                }
                if(bound){
                    // Revoke the earlier synthetic click relay before the
                    // separately authenticated read-only preview.
                    relay.close();
                    bound.preview.publish(source.frame);
                    await visit(page,new URL("/fixture-bound-view",url).href,"document.getElementById('bound-frame')!==null");
                    const c=bound.config;
                    assert.equal(await readBound(c.foreign_proof,c.grant),403);
                    assert.equal(await readBound(c.changed_proof,c.grant),403);
                    assert.equal(await readBound(c.proof,"a".repeat(43)),403);
                    assert.equal(await readBound(c.proof,c.grant,true),200);
                    console.log("SIGNED SYNTHETIC PREVIEW DISPLAY PASS; wrong actor/proof/grant denied");
                }
                if(process.argv[3]==="--hold-for-cancel"){
                    console.log("SYNTHETIC WINDOWS HELD FOR CANCELLATION");
                    // A private inherited pipe, no external control endpoint.
                    await new Promise(resolve=>{
                        process.stdin.once("end",resolve);
                        process.stdin.resume();
                    });
                    if(bound){
                        assert.equal(await readBound(bound.config.proof,bound.config.grant),403);
                        console.log("CANCELLED SIGNED SYNTHETIC PREVIEW DENIED");
                    }
                }
            }
        } catch(err) {
            primary=err;
            console.error("PRIMARY BROWSER FAILURE",err.message,"protocol bytes:",browser.receivedBytes,"stderr:",browser.diagnostic);
            throw err;
        } finally {
            try {await browser.close()}
            catch(err) {
                console.error("BROWSER CLOSE FAILURE",err.message);
                if(!primary)throw err;
            }
        }
    }
    try {await session("first",true)}
    finally {if(bound)bound.preview.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));fs.rmSync(root,{recursive:true,force:true})}
    console.log("TWO FRESH BROWSER PROFILES PASS; no external network, credentials or screenshot retained");
}
main().catch(e=>{console.error(e.message);process.exitCode=1});
