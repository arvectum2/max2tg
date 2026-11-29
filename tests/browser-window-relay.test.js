"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const {Readable}=require("node:stream");
const {createRelay}=require("./browser-window-relay");

async function call(relay,url,method="GET",body=""){
    const req=Readable.from([Buffer.from(body)]);
    req.url=url;req.method=method;
    req.headers={"content-type":"application/json","content-length":String(Buffer.byteLength(body))};
    const response={code:0,headers:null,body:null,writeHead(code,headers){this.code=code;this.headers=headers},end(body){this.body=body}};
    const handled=await relay.handle(req,response);
    return {handled,...response};
}
test("synthetic frame, exact one-use click and revoked path",async()=>{
    const relay=createRelay(),calls=[];
    const frame=Buffer.from([137,80,78,71,13,10,26,10]);
    const route=relay.publish(frame,async(x,y)=>calls.push([x,y]));
    assert.equal((await call(relay,"/fixture-view/foreign/frame.png")).handled,false);
    const image=await call(relay,route+"frame.png");
    assert.equal(image.code,200);assert.deepEqual(image.body,frame);
    assert.equal(image.headers["Cache-Control"],"no-store");
    assert.equal((await call(relay,route+"click","POST",'{"x":60,"y":45}')).code,200);
    assert.equal((await call(relay,route+"click","POST",'{"x":60,"y":45}')).code,403);
    assert.deepEqual(calls,[[60,45]]);
    relay.close();
    assert.equal((await call(relay,route+"frame.png")).handled,false);
});
test("no arbitrary control or automatic retry after denial",async()=>{
    for(const body of ['{"x":0,"y":0}','{"x":60,"y":45,"text":"synthetic"}','{"x":60.5,"y":45}','x'.repeat(100)]){
        const relay=createRelay();let count=0;
        const route=relay.publish(Buffer.alloc(8),async()=>count++);
        assert.equal((await call(relay,route+"navigate","POST",'{}')).code,404);
        assert.equal((await call(relay,route+"click","POST",body)).code,403);
        assert.equal(count,0);
        relay.close();
    }
});
