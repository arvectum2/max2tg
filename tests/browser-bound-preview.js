"use strict";
// Disposable synthetic fixture only. No live MAX content, text input,
// navigation, public listener or production Mini App endpoint.
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {spawnSync}=require("node:child_process");
const css=fs.readFileSync(path.join(__dirname,"../app/miniapp_ui/screen.css"));
const PNG=Buffer.from([137,80,78,71,13,10,26,10]);

function createBoundPreview(config,authorize){
    let frame=null;
    function publish(value){
        assert(frame===null&&Buffer.isBuffer(value)&&value.length<=4*1024*1024);
        assert(value.subarray(0,8).equals(PNG));frame=value;
    }
    function close(){frame=null;}
    async function handle(req,res){
        if(!["/fixture-bound-view","/fixture-bound-style.css","/fixture-bound-frame"].includes(req.url))return false;
        function send(code,type,body){
            res.writeHead(code,{"Content-Type":type,"Cache-Control":"no-store",
                "Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff",
                "Content-Security-Policy":"default-src 'none'; img-src blob:; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"});
            res.end(body);
        }
        if(req.url==="/fixture-bound-view"&&req.method==="GET"){
            send(200,"text/html; charset=utf-8",'<meta charset="utf-8"><title>MAX2TG — synthetic preview</title><link rel="stylesheet" href="/fixture-bound-style.css"><main><p class="brand">MAX2TG — тестовое окно</p><h1>Проверка изображения</h1><p>Синтетическая страница, не вход MAX.</p><img id="bound-frame" width="360" alt="Synthetic preview"></main>');
        }else if(req.url==="/fixture-bound-style.css"&&req.method==="GET")send(200,"text/css",css);
        else if(req.url==="/fixture-bound-frame"&&req.method==="POST"){
            try{
                assert(frame!==null);
                assert(req.headers["content-type"]==="application/json");
                const length=req.headers["content-length"];
                assert(typeof length==="string"&&/^[1-9][0-9]{0,4}$/.test(length)&&Number(length)<=20000);
                let size=0;const chunks=[];
                for await(const chunk of req){size+=chunk.length;assert(size<=20000);chunks.push(chunk);}
                assert(size===Number(length));
                assert(authorize(config,Buffer.concat(chunks))===true);
                assert(frame!==null);
                send(200,"image/png",frame);
            }catch{send(403,"text/plain","denied");}
        }else send(404,"text/plain","not found");
        return true;
    }
    return {publish,close,handle};
}
function loadFixture(configPath){
    const config=JSON.parse(fs.readFileSync(configPath,"utf8"));
    assert(config&&typeof config.registry==="string"&&/^[0-9a-f]{64}$/.test(config.key));
    return {config,preview:createBoundPreview(config,(c,body)=>{
        const result=spawnSync("/usr/bin/python3",["-B","-m","tests.bound_preview_authority",c.registry,c.key],
            {input:body,stdio:["pipe","ignore","ignore"],timeout:3000});
        return result.status===0&&!result.error;
    })};
}
module.exports={createBoundPreview,loadFixture};
