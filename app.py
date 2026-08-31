
import os, re, json, time, shutil, subprocess, tempfile
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import Optional

import gradio as gr
from google import genai
from google.genai import types

try:
    from gradio_client import Client as GradioClient
except Exception:
    GradioClient = None

APP_DIR = Path(__file__).parent
WORK = APP_DIR / "work"
WORK.mkdir(exist_ok=True)
MAX_SECONDS = 600
DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.7-flash")
DEFAULT_CHOU_SPACE = os.getenv("CHOU_TTS_SPACE", "Steve2412/Chou-Pro-TTS-SRT")

# ---------------------------
# Utilities
# ---------------------------
def cmd(args):
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr[-5000:] or "Command failed")
    return p.stdout

def duration(path):
    return float(cmd([
        "ffprobe","-v","error","-show_entries","format=duration",
        "-of","default=noprint_wrappers=1:nokey=1",str(path)
    ]).strip())

def media_ok(path):
    try:
        return Path(path).exists() and Path(path).stat().st_size > 0 and duration(path) > 0
    except Exception:
        return False

def clean_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("Gemini JSON မပြန်ပါ။")
    return json.loads(m.group(0))

def srt_time(sec):
    ms = int(round((sec - int(sec))*1000))
    total = int(sec)
    if ms >= 1000:
        total += 1; ms = 0
    h, rem = divmod(total,3600)
    m, s = divmod(rem,60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def make_srt(segments, total, out):
    weights = [max(1,len(re.findall(r"\S+", s["text"]))) for s in segments]
    totalw = sum(weights) or 1
    cur = 0
    rows=[]
    for i,(seg,w) in enumerate(zip(segments,weights),1):
        end=min(total, cur + max(.7,total*w/totalw))
        rows.append(f"{i}\n{srt_time(cur)} --> {srt_time(end)}\n{seg['text']}\n")
        cur=end
    out.write_text("\n".join(rows), encoding="utf-8")
    return out

# ---------------------------
# Settings
# API keys entered in this UI are session-only by design.
# For persistent admin configuration, use Hugging Face Secrets.
# ---------------------------
def initial_settings():
    return {
        "gemini_key": os.getenv("GEMINI_API_KEY",""),
        "gemini_model": os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
        "chou_space": os.getenv("CHOU_TTS_SPACE", DEFAULT_CHOU_SPACE),
        "chou_token": os.getenv("HF_TOKEN",""),
        "chou_endpoint": os.getenv("CHOU_ENDPOINT",""),
        "chou_language": os.getenv("CHOU_LANGUAGE","my"),
        "chou_voice": os.getenv("CHOU_VOICE",""),
        "admin_enabled": bool(os.getenv("ADMIN_PASSWORD")),
    }

def save_session_settings(gemini_key, model, chou_space, hf_token, endpoint, language, voice, admin_password, session):
    # Do not write API keys to disk. They live only in this user's server-side session.
    if os.getenv("ADMIN_PASSWORD") and admin_password != os.getenv("ADMIN_PASSWORD"):
        raise gr.Error("Admin password မမှန်ပါ။")
    if not gemini_key:
        raise gr.Error("GEMINI_API_KEY ထည့်ပါ။")
    session = dict(session or {})
    session.update({
        "gemini_key": gemini_key.strip(),
        "gemini_model": (model or DEFAULT_MODEL).strip(),
        "chou_space": (chou_space or DEFAULT_CHOU_SPACE).strip(),
        "chou_token": (hf_token or "").strip(),
        "chou_endpoint": (endpoint or "").strip(),
        "chou_language": (language or "my").strip(),
        "chou_voice": (voice or "").strip(),
    })
    return session, "✅ Settings saved for this browser session. Persistent keys should be stored in Hugging Face Secrets."

def clear_session(session):
    return {}, "🔒 Session API keys cleared."

def effective_key(session):
    return (session or {}).get("gemini_key") or os.getenv("GEMINI_API_KEY","")

def gemini_client(session):
    key=effective_key(session)
    if not key:
        raise RuntimeError("Gemini API Key မထည့်ရသေးပါ။ Settings → Gemini API Key မှာထည့်ပါ။")
    return genai.Client(api_key=key)

# ---------------------------
# Gemini video understanding
# ---------------------------
def gemini_recap(video_path, target_seconds, extra, session, progress):
    c=gemini_client(session)
    model=(session or {}).get("gemini_model") or DEFAULT_MODEL
    src_duration=duration(video_path)

    progress(.05, desc="Gemini File API သို့ video upload...")
    f=c.files.upload(file=str(video_path))
    for _ in range(300):
        state=getattr(f,"state",None)
        name=getattr(state,"name","") if state else ""
        if name=="ACTIVE": break
        if name=="FAILED": raise RuntimeError("Gemini video processing failed.")
        time.sleep(2)
        f=c.files.get(name=f.name)
    else:
        raise TimeoutError("Gemini video processing timeout.")

    target=min(int(target_seconds),MAX_SECONDS)
    prompt=f"""
မင်းက AR Studio အတွက် Professional Burmese Movie Recap Writer ဖြစ်တယ်။
ဒီ video ကို အစ၊ အလယ်၊ အဆုံး၊ ဇာတ်သိမ်းအထိ သေချာလေ့လာပြီး
မြန်မာ Unicode နဲ့ original recap narration ရေးပါ။

SOURCE VIDEO DURATION: {src_duration:.2f} seconds
TARGET FINAL NARRATION: {target} seconds
HARD MAXIMUM: 600 seconds

မဖြစ်မနေ:
- ဇာတ်လမ်းကို ending အထိ ပြီးပြည့်စုံစွာ ရှင်းပြ။
- Video ထဲမရှိတဲ့ character/event/twist ကို မတီထွင်။
- မူရင်း dialogue/screenplay ကိုရှည်ရှည် မကူး။
- စကားပြောသလို သဘာဝကျပြီး cinematic, engaging Burmese ဖြစ်ရမည်။
- Hook → setup → conflict → escalation → climax → ending အစဉ်လိုက်။
- "Scene:", "Visual:", camera instruction, creator tip မရေး။
- Narration အတွက် ပြောရမယ့် Burmese စာသားပဲ ရေး။
- Target duration ထက် မကျော်အောင် အတိုချုံး။
- Segment တစ်ခုချင်းစီအတွက် source_start/source_end timestamp ထည့်။
- Timestamp များသည် 0 မှ {src_duration:.2f} အတွင်းသာ။
- Ending ကို မဖြတ်ထားရ။
- Output JSON တစ်ခုတည်းသာ။

Additional context:
{extra or "မရှိပါ။"}

JSON:
{{
 "title": "string",
 "hook": "string",
 "summary": "string",
 "segments": [
   {{
     "id": "seg_001",
     "text": "မြန်မာ narration",
     "source_start": 0.0,
     "source_end": 8.0
   }}
 ]
}}
"""
    progress(.18, desc="⚡ Gemini က movie ကိုလေ့လာပြီး script ရေးနေသည်...")
    r=c.models.generate_content(
        model=model,
        contents=[f,prompt],
        config=types.GenerateContentConfig(
            temperature=.25,
            response_mime_type="application/json"
        )
    )
    data=clean_json(r.text)
    segs=[]
    for i,s in enumerate(data.get("segments",[]),1):
        text=str(s.get("text","")).strip()
        if not text: continue
        a=max(0,min(float(s.get("source_start",0)),src_duration))
        b=max(a+.5,min(float(s.get("source_end",a+1)),src_duration))
        segs.append({"id":s.get("id",f"seg_{i:03d}"),"text":text,
                     "source_start":a,"source_end":b})
    if not segs: raise RuntimeError("Gemini script segments မရှိပါ။")
    data["segments"]=segs
    progress(.45, desc="✅ Burmese recap script ပြီးပါပြီ")
    return data

# ---------------------------
# Chou Pro TTS/SRT via Gradio
# ---------------------------
def chou_tts(text, workdir, session, progress):
    if GradioClient is None:
        raise RuntimeError("gradio_client install မဖြစ်ပါ။")
    s=session or {}
    space=s.get("chou_space") or DEFAULT_CHOU_SPACE
    token=s.get("chou_token") or os.getenv("HF_TOKEN") or None
    endpoint=s.get("chou_endpoint") or os.getenv("CHOU_ENDPOINT","")
    progress(.55, desc="🔊 Chou Pro TTS/SRT ကိုခေါ်နေသည်...")
    client=GradioClient(space, hf_token=token, verbose=False)

    api=client.view_api(return_format="dict")
    named=api.get("named_endpoints",{}) if isinstance(api,dict) else {}
    if endpoint and endpoint not in named:
        raise RuntimeError(f"CHOU_ENDPOINT မတွေ့ပါ။ Available endpoints: {list(named)}")
    if not endpoint:
        ranked=[]
        for name,spec in named.items():
            low=name.lower()
            score=sum(k in low for k in ("tts","speech","voice","synthesize","generate","predict"))
            ranked.append((score,name,spec))
        ranked.sort(reverse=True)
        if not ranked or ranked[0][0] <= 0:
            raise RuntimeError(f"Chou API endpoint မတွေ့ပါ။ Use via API မှ endpoint ကို Settings ထဲ CHOU_ENDPOINT မှာထည့်ပါ။ Available: {list(named)}")
        endpoint=ranked[0][1]
    spec=named.get(endpoint,{})
    params=spec.get("parameters",[]) if isinstance(spec,dict) else []

    args=[]
    for p in params:
        name=str(p.get("name","")).lower()
        typ=str(p.get("type","")).lower()
        required=bool(p.get("required",False))
        if "file" in typ:
            raise RuntimeError("Chou endpoint က file input တောင်းနေပါတယ်။ Settings/Use via API schema အတိုင်း provider ကိုပြင်ရပါမယ်။")
        if any(k in name for k in ("text","script","input","prompt")):
            args.append(text)
        elif any(k in name for k in ("language","lang")):
            args.append(s.get("chou_language") or "my")
        elif any(k in name for k in ("voice","speaker")):
            args.append(s.get("chou_voice") or "")
        elif required:
            args.append(p.get("default",""))

    result=client.predict(*args,api_name=endpoint)

    found=[]
    def walk(x):
        if isinstance(x,str):
            found.append(x)
        elif isinstance(x,dict):
            for v in x.values(): walk(v)
        elif isinstance(x,(list,tuple)):
            for v in x: walk(v)
    walk(result)

    audio=next((x for x in found if x.lower().endswith((".wav",".mp3",".m4a",".flac",".ogg")) and Path(x).exists()),None)
    srt=next((x for x in found if x.lower().endswith(".srt") and Path(x).exists()),None)
    if not audio:
        raise RuntimeError(f"Chou TTS audio မရပါ။ endpoint={endpoint}; result={result}")
    aout=workdir/"voice.wav"; shutil.copy2(audio,aout)
    sout=None
    if srt:
        sout=workdir/"voice.srt"; shutil.copy2(srt,sout)
    progress(.68, desc="✅ Voice/SRT ရပါပြီ")
    return aout,sout

# ---------------------------
# Video editing
# ---------------------------
def extract_clips(src,segs,folder,progress):
    folder.mkdir(exist_ok=True)
    clips=[]
    for i,s in enumerate(segs,1):
        out=folder/f"clip_{i:04d}.mp4"
        cmd([
            "ffmpeg","-y","-ss",str(s["source_start"]),"-to",str(s["source_end"]),
            "-i",str(src),"-an",
            "-vf","scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920",
            "-r","30","-c:v","libx264","-preset","veryfast","-crf","23",
            "-pix_fmt","yuv420p",str(out)
        ])
        clips.append(out)
        progress(.70+.08*i/max(1,len(segs)),desc=f"Video clip {i}/{len(segs)}")
    return clips

def concat(clips,out):
    lf=out.parent/"concat.txt"
    lf.write_text("".join(f"file '{c.as_posix()}'\n" for c in clips),encoding="utf-8")
    cmd(["ffmpeg","-y","-f","concat","-safe","0","-i",str(lf),"-c","copy",str(out)])
    return out

def render(silent,voice,srt,out,progress):
    vd=duration(voice)
    if vd>MAX_SECONDS+.1:
        raise RuntimeError(f"Voice duration {vd:.1f}s > 600s. Script ကိုတိုအောင်ပြန် generate လုပ်ပါ။")
    # Normalize final video and attach narration.
    args=["ffmpeg","-y","-i",str(silent),"-i",str(voice)]
    if srt and Path(srt).exists():
        # Escape subtitle path for ffmpeg filter.
        sp=str(srt).replace("\\","/").replace(":","\\:")
        args += ["-vf",f"subtitles={sp}"]
    args += ["-map","0:v:0","-map","1:a:0","-t",str(min(vd,MAX_SECONDS)),
             "-c:v","libx264","-preset","veryfast","-crf","23",
             "-pix_fmt","yuv420p","-c:a","aac","-b:a","128k",
             "-movflags","+faststart",str(out)]
    progress(.92,desc="🎬 Final MP4 render...")
    cmd(args)
    fd=duration(out)
    if fd>MAX_SECONDS+.1: raise RuntimeError("Final video > 600 seconds.")
    progress(1,desc="🎉 AR Studio Recap ပြီးပါပြီ")
    return out,fd

# ---------------------------
# Main pipeline
# ---------------------------
def generate(video,target_minutes,extra,session,progress=gr.Progress()):
    if not video: raise gr.Error("Movie file တင်ပါ။")
    if not effective_key(session): raise gr.Error("Settings ထဲ GEMINI_API_KEY ထည့်ပါ။")
    work=WORK/f"{int(time.time()*1000)}"; work.mkdir(parents=True,exist_ok=True)
    src=work/Path(video).name; shutil.copy2(video,src)
    target=min(int(float(target_minutes)*60),MAX_SECONDS)

    try:
        data=gemini_recap(src,target,extra,session,progress)
        script="\n".join(x["text"] for x in data["segments"])

        voice,srt=chou_tts(script,work,session,progress)
        vd=duration(voice)
        if vd>MAX_SECONDS:
            raise RuntimeError("TTS output က 10 မိနစ်ကျော်နေပါတယ်။ Target Duration ကိုလျှော့ပြီး ပြန်လုပ်ပါ။")

        clips=extract_clips(src,data["segments"],work/"clips",progress)
        silent=concat(clips,work/"silent.mp4")
        if not srt:
            srt=make_srt(data["segments"],vd,work/"voice.srt")
        final,fd=render(silent,voice,srt,work/"AR_Studio_Recap.mp4",progress)

        report={
            "brand":"AR Studio",
            "title":data.get("title",""),
            "source_duration":duration(src),
            "final_duration":fd,
            "target_duration":target,
            "gemini_model":(session or {}).get("gemini_model") or DEFAULT_MODEL,
            "tts_space":(session or {}).get("chou_space") or DEFAULT_CHOU_SPACE,
            "script":script,
            "segments":data["segments"]
        }
        rp=work/"project.json"; rp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        return str(final),script,str(srt),json.dumps(report,ensure_ascii=False,indent=2)
    except Exception as e:
        raise gr.Error(str(e))

# ---------------------------
# Premium UI
# ---------------------------
CSS=r"""
:root{--ar-bg:#07070b;--ar-card:#101017;--ar-border:#262633;--ar-text:#f7f7fb;--ar-muted:#9b9baa;--ar-accent:#a78bfa}
body{background:var(--ar-bg)!important;color:var(--ar-text)!important}
.gradio-container{max-width:1400px!important;margin:auto!important}
.ar-hero{padding:38px 24px 24px;border:1px solid #252532;border-radius:24px;background:radial-gradient(circle at 15% 0%,#26184b 0,#11101b 36%,#0a0a0f 72%);margin-bottom:18px}
.ar-logo{font-size:42px;font-weight:900;letter-spacing:-2px}
.ar-sub{color:#b9b9c7;font-size:16px}
.ar-badge{display:inline-block;padding:7px 12px;border:1px solid #3b315c;border-radius:999px;color:#cfc3ff;background:#171225}
.ar-card{border:1px solid var(--ar-border);border-radius:20px;background:var(--ar-card);padding:18px}
footer{display:none!important}
"""

with gr.Blocks(title="AR Studio — Movie Recap",css=CSS,theme=gr.themes.Soft(primary_hue="violet",neutral_hue="slate")) as app:
    session=gr.State(initial_settings())

    gr.HTML("""
    <div class="ar-hero">
      <div class="ar-badge">AI MOVIE RECAP STUDIO</div>
      <div class="ar-logo">AR Studio</div>
      <div class="ar-sub">Movie → Burmese Recap → Voice → SRT → Cinematic 9:16 MP4</div>
      <div class="ar-sub" style="margin-top:8px">Maximum final duration: <b>10 minutes / 600 seconds</b></div>
    </div>
    """)

    with gr.Tabs():
        with gr.Tab("🎬 Create Recap"):
            with gr.Row():
                with gr.Column(scale=2,elem_classes="ar-card"):
                    video=gr.Video(label="Upload Movie / Video",type="filepath")
                    target=gr.Dropdown([1,1.5,2,3,5,7,10],value=10,label="Target Duration (minutes)")
                    extra=gr.Textbox(label="Optional Story Context",lines=3,placeholder="Character names / pronunciation / extra instructions...")
                    generate_btn=gr.Button("✨ GENERATE AR STUDIO RECAP",variant="primary",size="lg")
                with gr.Column(scale=3,elem_classes="ar-card"):
                    final=gr.Video(label="Final Recap")
                    with gr.Row():
                        script=gr.Textbox(label="Burmese Narration",lines=18)
                        report=gr.Code(label="Project JSON",language="json")
                    srt=gr.File(label="Download SRT")

            generate_btn.click(generate,[video,target,extra,session],[final,script,srt,report])

        with gr.Tab("⚙️ Settings"):
            gr.Markdown("## AR Studio Settings\n**API keys entered here are session-only. For permanent admin configuration, use Hugging Face Secrets.**")
            with gr.Row():
                with gr.Column(elem_classes="ar-card"):
                    gemini_key=gr.Textbox(label="Gemini API Key",type="password")
                    gemini_model=gr.Textbox(label="Gemini Model",value=DEFAULT_MODEL)
                    save_btn=gr.Button("Save Gemini Settings",variant="primary")
                with gr.Column(elem_classes="ar-card"):
                    chou_space=gr.Textbox(label="Chou TTS/SRT Space",value=DEFAULT_CHOU_SPACE)
                    hf_token=gr.Textbox(label="HF Token (only if private)",type="password")
                    chou_endpoint=gr.Textbox(label="CHOU_ENDPOINT (optional)")
                    chou_language=gr.Textbox(label="Chou language",value="my")
                    chou_voice=gr.Textbox(label="Chou voice (optional)")
            admin_password=gr.Textbox(label="Admin password (only if ADMIN_PASSWORD secret is configured)",type="password")
            settings_status=gr.Markdown()
            save_btn.click(
                save_session_settings,
                [gemini_key,gemini_model,chou_space,hf_token,chou_endpoint,chou_language,chou_voice,admin_password,session],
                [session,settings_status]
            )
            clear_btn=gr.Button("🔒 Clear Session API Keys")
            clear_btn.click(clear_session,[session],[session,settings_status])

            gr.Markdown("""
### Recommended Hugging Face Secrets
`GEMINI_API_KEY` — Gemini key  
`HF_TOKEN` — only if the Chou Space is private  
`ADMIN_PASSWORD` — optional admin protection  
`GEMINI_MODEL` — default `gemini-3.7-flash`  
`CHOU_TTS_SPACE` — `Steve2412/Chou-Pro-TTS-SRT`  
`CHOU_ENDPOINT` — optional, only when automatic endpoint discovery picks the wrong API endpoint
""")

        with gr.Tab("📚 Projects / Workflow"):
            gr.Markdown("""
### AR Studio Pipeline

**1. Upload** → movie metadata and validation  
**2. Gemini Video Understanding** → full story analysis  
**3. Burmese Script** → hook, story, climax, ending  
**4. Timestamp Plan** → source video ranges, no scene-detection system  
**5. Chou Pro TTS/SRT** → Burmese voice + subtitles  
**6. FFmpeg** → crop, concatenate, subtitle, encode  
**7. Validation** → MP4/audio/duration checks  
**8. Export** → final 9:16 MP4, maximum 600 seconds

### Planned premium features
- Script editor
- Timestamp editor
- Voice regeneration
- Subtitle themes
- Music library
- Project history
- Batch queue
- Admin analytics
- Login/OAuth
- Persistent object storage
""")

    gr.Markdown("### AR Studio • Original commentary workflow • Upload only videos you have rights or permission to process.")

if __name__=="__main__":
    app.queue(max_size=8).launch(server_name="0.0.0.0",server_port=7860)
