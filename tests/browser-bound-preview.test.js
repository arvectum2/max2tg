"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const {Readable}=require("node:stream");
const {createBoundPreview}=require("./browser-bound-preview");

async function request(preview,body="",method="POST",url="/fixture-bound-frame"){
    const req=Readable.from([Buffer.from(body)]);
    req.method=method;req.url=url;
    req.headers={"content-type":"application/json","content-length":String(Buffer.byteLength(body))};
    const res={code:0,headers:null,body:null,writeHead(code,headers){this.code=code;this.headers=headers},end(body){this.body=body}};
    return {handled:await preview.handle(req,res),...res};
}

test("synthetic preview demands authorization on each read and is revoked on close",async()=>{
    let allowed=true;let calls=0;
    const preview=createBoundPreview({},(_,body)=>{calls++;return allowed&&body.toString()==="synthetic"});
    const frame=Buffer.from([137,80,78,71,13,10,26,10]);
    assert.equal((await request(preview,"synthetic")).code,403);
    preview.publish(frame);
    assert.equal((await request(preview,"synthetic","GET")).code,404);
    assert.equal((await request(preview,"other")).code,403);
    const result=await request(preview,"synthetic");
    assert.equal(result.code,200);assert.deepEqual(result.body,frame);
    assert.equal(result.headers["Cache-Control"],"no-store");
    allowed=false;assert.equal((await request(preview,"synthetic")).code,403);
    assert.equal(calls,3);
    preview.close();assert.equal((await request(preview,"synthetic")).code,403);
});
