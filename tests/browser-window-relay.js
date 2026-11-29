"use strict";
// Synthetic-only loopback relay. No text input, live MAX, credentials,
// arbitrary CDP methods, navigation or production HTTP endpoint.
const assert = require("node:assert/strict");
const {randomBytes} = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const css=fs.readFileSync(path.join(__dirname,"../app/miniapp_ui/screen.css"));
const viewerScript=Buffer.from(`
"use strict";
const frame=document.getElementById("frame");
const status=document.getElementById("status");
let clicked=false;
frame.addEventListener("click",async event=>{
    if(clicked || !frame.complete || frame.naturalWidth<1)return;
    clicked=true;
    const box=frame.getBoundingClientRect();
    const x=Math.floor((event.clientX-box.left)*frame.naturalWidth/box.width);
    const y=Math.floor((event.clientY-box.top)*frame.naturalHeight/box.height);
    try {
        const response=await fetch("./click",{
            method:"POST",headers:{"Content-Type":"application/json"},
            credentials:"omit",cache:"no-store",redirect:"error",
            body:JSON.stringify({x,y})
        });
        status.textContent=response.ok?"Synthetic click confirmed":"Synthetic click denied";
    }catch{status.textContent="Synthetic click unavailable";}
});
`);
function createRelay() {
    let active=null;
    function publish(frame,click) {
        assert(active===null);
        assert(Buffer.isBuffer(frame)&&frame.length<=4*1024*1024);
        const key=randomBytes(24).toString("hex");
        active={key,frame,click,used:false};
        return "/fixture-view/"+key+"/";
    }
    function close(){active=null}
    async function handle(req,res) {
        const prefix=active&&"/fixture-view/"+active.key+"/";
        if(!prefix||!req.url.startsWith(prefix))return false;
        const current=active;
        const route=req.url.slice(prefix.length);
        function send(code,type,body){
            res.writeHead(code,{"Content-Type":type,"Cache-Control":"no-store",
                "Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff",
                "Content-Security-Policy":"default-src 'none'; img-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"});
            res.end(body);
        }
        if(req.method==="GET"&&route===""){
            send(200,"text/html; charset=utf-8",
                '<!doctype html><meta charset="utf-8"><title>Synthetic Mini App preview</title>'+
                '<link rel="stylesheet" href="./style.css"><main><p class="brand">MAX2TG — synthetic fixture</p>'+
                '<h1>Тестовое окно</h1><img id="frame" width="360" alt="Synthetic browser preview" src="./frame.png">'+
                '<p id="status" role="status">Synthetic preview</p></main><script src="./viewer.js"></script>');
        }else if(req.method==="GET"&&route==="style.css")send(200,"text/css",css);
        else if(req.method==="GET"&&route==="viewer.js")send(200,"text/javascript",viewerScript);
        else if(req.method==="GET"&&route==="frame.png")send(200,"image/png",current.frame);
        else if(req.method==="POST"&&route==="click"){
            const length=req.headers["content-length"];
            if(current.used||req.headers["content-type"]!=="application/json"||
                typeof length!=="string"||!/^[1-9][0-9]?$/.test(length)){
                send(403,"text/plain","denied");return true;
            }
            current.used=true;
            try {
                const chunks=[];let size=0;
                for await(const chunk of req){
                    size+=chunk.length;
                    if(size>99)throw Error("bounded fixture body");
                    chunks.push(chunk);
                }
                assert.equal(size,Number(length));
                const data=JSON.parse(Buffer.concat(chunks).toString("utf8"));
                assert.deepEqual(Object.keys(data).sort(),["x","y"]);
                assert(Number.isInteger(data.x)&&Number.isInteger(data.y));
                // ONLY the fixed synthetic button, not general remote input.
                assert(data.x>=20&&data.x<220&&data.y>=20&&data.y<80);
                assert(active===current);
                await current.click(data.x,data.y);
                send(200,"text/plain","fixture confirmed");
            } catch{send(403,"text/plain","denied")}
        }else send(404,"text/plain","not found");
        return true;
    }
    return {publish,close,handle};
}
module.exports={createRelay};
