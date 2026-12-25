"""What each app really sends to the spark-llm slot, as one test.

    python3 scripts/llm-callers.py http://192.168.6.19:8001 mistral-5-nano

Run it against a new model before it goes live. It covers thinking on and off,
tiny token limits, JSON schemas, tool calls, old chats, images and the Responses
API. Takes about a minute.
"""
import sys,json,time,base64,zlib,struct,random,urllib.request,urllib.error
from concurrent.futures import ThreadPoolExecutor
U,M=sys.argv[1],sys.argv[2]; OFF={"chat_template_kwargs":{"enable_thinking":False}}
def post(b,timeout=170):
    t=time.time(); r=urllib.request.Request(U+"/v1/chat/completions",json.dumps({"model":M,**b}).encode(),{"content-type":"application/json"})
    try: d=json.load(urllib.request.urlopen(r,timeout=timeout))
    except urllib.error.HTTPError as e: return None,f"HTTP {e.code} {e.read()[:200]}",time.time()-t
    return d,(d["choices"][0]["message"].get("content") or ""),time.time()-t
def u(c): return [{"role":"user","content":c}]
def png(w,h,noise=False,rgb=(200,30,30)):
    row=lambda y:b"\0"+(random.randbytes(w*3) if noise else bytes(rgb)*w)
    raw=b"".join(row(y) for y in range(h)); ch=lambda t,d:struct.pack(">I",len(d))+t+d+struct.pack(">I",zlib.crc32(t+d))
    return "data:image/png;base64,"+base64.b64encode(b"\x89PNG\r\n\x1a\n"+ch(b"IHDR",struct.pack(">IIBBBBB",w,h,8,2,0,0,0))+ch(b"IDAT",zlib.compress(raw,1))+ch(b"IEND",b"")).decode()
img=lambda i:{"type":"image_url","image_url":{"url":i}}
S={"type":"object","properties":{"title":{"type":"string"},"score":{"type":"integer"},"tags":{"type":"array","items":{"type":"string"}}},"required":["title","score","tags"],"additionalProperties":False}
T=[{"type":"function","function":{"name":"get_weather","description":"Weather for a city","parameters":{"type":"object","properties":{"city":{"type":"string"}},"required":["city"]}}}]
story="A hobbyist ran a 95B mixture-of-experts language model on a desktop computer and measured 45 tokens per second. "*12
def js(x): d=json.loads(x); return isinstance(d["title"],str) and isinstance(d["score"],int)
hist=[*u("Weather in Lisbon?"),{"role":"assistant","content":None,"tool_calls":[{"id":"chatcmpl-tool-0f3b34afbca74eb6a5b927db","type":"function","function":{"name":"get_weather","arguments":"{\"city\":\"Lisbon\"}"}}]},{"role":"tool","tool_call_id":"chatcmpl-tool-0f3b34afbca74eb6a5b927db","content":"18C, sunny"},{"role":"user","content":"So what is it like there?"}]
C={
"chat title, 24 tokens (club)":({"messages":[{"role":"system","content":"Write a title of 3 to 6 words for this chat. Reply with the title only."},*u("How do I prune tomato plants in July?")],"max_tokens":24,"temperature":.3,**OFF},lambda x,d:0<len(x)<90),
"one word, no thinking":({"messages":u("Reply with exactly: ready"),"max_tokens":8,**OFF},lambda x,d:"ready" in x.lower()),
"strict JSON (hn.fm, radio)":({"messages":u(story+"\nGive a title, a score 1-10 and tags."),"max_tokens":400,"temperature":.7,"response_format":{"type":"json_schema","json_schema":{"name":"answer","strict":True,"schema":S}},**OFF},lambda x,d:js(x)),
"JSON object (endless)":({"messages":u(story+'\nReply as JSON: {"title": str, "score": int, "tags": [str]}'),"max_tokens":500,"response_format":{"type":"json_object"},**OFF},lambda x,d:js(x)),
"FLUX prompt rewrite":({"messages":u("Rewrite as one rich image caption of about 120 words: a red fox in snow"),"max_tokens":600,"temperature":.7,"chat_template_kwargs":{"reasoning_effort":"off","enable_thinking":False}},lambda x,d:len(x.split())>50 and "fox" in x.lower()),
"Hermes effort medium":({"messages":u("What is 17*23? Number only."),"reasoning_effort":"medium"},lambda x,d:"391" in x),
"Hermes effort xhigh":({"messages":u("What is 17*23? Number only."),"reasoning_effort":"xhigh"},lambda x,d:"391" in x),
"nothing set (Open WebUI)":({"messages":u("What is 17*23? Number only.")},lambda x,d:"391" in x),
"tool call, quick":({"messages":u("What's the weather in Lisbon?"),"tools":T,"max_tokens":200,**OFF},lambda x,d:"Lisbon" in d["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]),
"old chat with Qwen tool ids":({"messages":hist,"tools":T,**OFF,"max_tokens":200},lambda x,d:"18" in x or "sunny" in x.lower()),
"system message mid-chat":({"messages":[{"role":"system","content":"Be brief."},*u("hi"),{"role":"assistant","content":"Hello!"},{"role":"system","content":"Answer in French."},*u("What colour is the sky?")],**OFF,"max_tokens":60},lambda x,d:"bleu" in x.lower()),
"image, small":({"messages":u([{"type":"text","text":"Main colour? One word."},img(png(256,256))]),**OFF,"max_tokens":20},lambda x,d:"red" in x.lower()),
"image, 12 megapixels":({"messages":u([{"type":"text","text":"Main colour? One word."},img(png(4000,3000))]),**OFF,"max_tokens":20},lambda x,d:"red" in x.lower()),
"image, wide panorama":({"messages":u([{"type":"text","text":"Main colour? One word."},img(png(6000,600))]),**OFF,"max_tokens":20},lambda x,d:"red" in x.lower()),
"8 images, colour of the last":({"messages":u([{"type":"text","text":"What colour is the LAST image? One word."}]+[img(png(1024,1024))]*7+[img(png(1024,1024,rgb=(20,40,220)))]),**OFF,"max_tokens":20},lambda x,d:"blue" in x.lower()),
"4 MP noise image (worst case)":({"messages":u([{"type":"text","text":"Is this a photo of a cat? yes or no"},img(png(2048,2048,True))]),**OFF,"max_tokens":20},lambda x,d:"no" in x.lower()),
"JSON schema while thinking":({"messages":u(story+"\nGive a title, a score 1-10 and tags."),"response_format":{"type":"json_schema","json_schema":{"name":"answer","strict":True,"schema":S}}},lambda x,d:js(x)),
"tool call while thinking":({"messages":u("What's the weather in Lisbon?"),"tools":T},lambda x,d:"Lisbon" in d["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]),
}
def firecrawl():
    b={"model":M,"input":[{"role":"system","content":"Extract."},{"role":"user","content":[{"type":"input_text","text":story}]}],
       "text":{"format":{"type":"json_schema","name":"x","strict":True,"schema":S}},"max_output_tokens":3000}
    t=time.time(); r=urllib.request.Request(U+"/v1/responses",json.dumps(b).encode(),{"content-type":"application/json"})
    try: x=[o for o in json.load(urllib.request.urlopen(r,timeout=170))["output"] if o["type"]=="message"][0]["content"][0]["text"]; ok=js(x)
    except urllib.error.HTTPError as e: x,ok=str(e.read()[:200]),False
    except Exception as e: x,ok=repr(e),False
    return f"{'PASS' if ok else 'FAIL'}  {'Responses API (Firecrawl)':32} {time.time()-t:5.1f}s  out=   -  {x[:90]!r}",ok
def run(k):
    b,f=C[k]; d,x,s=post(b)
    try: ok=d is not None and bool(f(x,d))
    except Exception as e: ok=False; x+=f" [{type(e).__name__}]"
    return f"{'PASS' if ok else 'FAIL'}  {k:32} {s:5.1f}s  out={d['usage']['completion_tokens'] if d else '-':>4}  {x[:90]!r}",ok
with ThreadPoolExecutor(3) as p: R=list(p.map(lambda k: run(k) if k else firecrawl(),[*C,None]))
print("\n".join(r for r,_ in R)); print(sum(o for _,o in R),"of",len(R)); sys.exit(not all(o for _,o in R))
