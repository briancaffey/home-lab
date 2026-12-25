"""python3 test_compat.py"""
import asyncio,json
import compat as c
t=c.translate
U={"role":"user","content":"q"}; S={"role":"system","content":"s"}; A={"role":"assistant","content":"a"}
a=t({"messages":[S,U],"max_tokens":24,"chat_template_kwargs":{"enable_thinking":False}})
assert a=={"messages":[S,U,c.CLOSED],"max_tokens":24,"reasoning_effort":"low","add_generation_prompt":False,"continue_final_message":True},a
assert t({"messages":[U]})=={"messages":[U],"reasoning_effort":"high"}
assert t({"messages":[U],"reasoning_effort":"xhigh"})["reasoning_effort"]=="high"
assert t({"messages":[U],"reasoning_effort":"max"})["reasoning_effort"]=="max"
assert t({"messages":[U],"reasoning_effort":"bogus"})["reasoning_effort"]=="bogus"
for e in ("none","off","minimal"): assert t({"messages":[U],"reasoning_effort":e})["messages"][-1] is c.CLOSED
assert t({"messages":[U,A],"reasoning_effort":"none"})["messages"]==[U,A]
m=t({"messages":[S,S,U,A,S,U,{"role":"system","content":[{"type":"text","text":"z"}]}]})["messages"]
assert [x["role"] for x in m]==["system","system","user","assistant","user","user","user"] and m[4]["content"]=="[System note] s" and m[6]["content"][1]["text"]=="z"
got={}
async def app(s,r,_):
    m=await r(); got.update(s=s,b=m["body"])
def go(raw,chunks=2,path="/v1/chat/completions"):
    n=max(1,len(raw)//chunks); parts=[raw[i:i+n] for i in range(0,len(raw),n)] or [b""]
    it=iter([{"type":"http.request","body":p,"more_body":i<len(parts)-1} for i,p in enumerate(parts)])
    async def rec(): return next(it)
    asyncio.run(c.Compat(app)({"type":"http","method":"POST","path":path,"headers":[(b"Content-Length",b"1"),(b"x",b"y")]},rec,None))
go(json.dumps({"messages":[{"role":"user","content":"é"}],"stream":True}).encode(),3)
assert dict(got["s"]["headers"])[b"content-length"]==str(len(got["b"])).encode() and json.loads(got["b"])["messages"][0]["content"]=="é"
go(b"{bad"); assert got["b"]==b"{bad"
go(b"[1]"); assert got["b"]==b"[1]"
r=c.translate_responses({"input":[{"role":"user","content":[{"type":"input_text","text":"a"},{"type":"input_text","text":"b"}]},{"type":"function_call","name":"f"},{"role":"user","content":[{"type":"input_text","text":"a"},{"type":"input_image"}]}],"reasoning":{"effort":"medium","summary":"auto"}})
assert r["input"][0]["content"]=="a\nb" and r["input"][1]=={"type":"function_call","name":"f"} and len(r["input"][2]["content"])==2 and r["reasoning"]=={"effort":"high","summary":"auto"}
assert c.translate_responses({"input":"hi","reasoning":None})=={"input":"hi","reasoning":None}
go(b'{"input":[{"role":"user","content":[{"type":"input_text","text":"z"}]}]}',path="/v1/responses"); assert json.loads(got["b"])["input"][0]["content"]=="z"
go(b"{ }",1,"/v1/completions"); assert got["b"]==b"{ }"
print("compat ok")
