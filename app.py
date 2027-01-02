import os
import io
import time
import uuid
import base64
import secrets
from flask import Flask, Request, request, jsonify, render_template_string, send_file, session, abort
from werkzeug.utils import secure_filename
from analysis_engine import load_uploaded_datasets
from vaccination_dashboard import dashboard
from report_builder import build_dataset_analysis, report_many, report_many_word
from predictive_analysis import train_binary

class MemoryOnlyRequest(Request):
    """Keep multipart uploads in RAM; never spool original uploads to temporary disk."""
    def _get_file_stream(self, total_content_length, content_type, filename=None, content_length=None):
        return io.BytesIO()


app = Flask(__name__)
app.request_class = MemoryOnlyRequest
app.secret_key = os.environ.get("SESSION_SECRET") or os.urandom(32)
app.config["MAX_CONTENT_LENGTH"] = 101 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
REPORT_CACHE = {}
REPORT_TTL_SECONDS = 30 * 60
MAX_CACHED_REPORTS = 50
MAX_CACHED_REPORT_BYTES = 30 * 1024 * 1024
MAX_SINGLE_REPORT_BYTES = 10 * 1024 * 1024
MAX_CHARTS_PER_ANALYSIS = 40

@app.after_request
def prevent_cached_private_reports(response):
    # Avoid browser caches resurrecting a previous results page after returning home.
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    return response

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Prism Data Studio</title>
<style>
*{box-sizing:border-box}body{margin:0;font-family:Inter,system-ui,Arial;color:#f1f0ff;background:radial-gradient(ellipse at 80% 0%,#49377e,#151a36 50%,#080e20);min-height:100vh}
main{max-width:1080px;margin:auto;padding:24px}.hero,.panel{background:linear-gradient(145deg,#30375c,#1c2341);border:1px solid #7469a8;border-radius:24px;padding:24px;margin:18px 0;box-shadow:0 16px 40px #05081788}
.hero{perspective:900px;overflow:hidden;position:relative}.hero h1{font-size:clamp(2.2rem,6vw,4.5rem);margin:0;color:#e3dcff;letter-spacing:-.04em}
.hero p,.muted{color:#c6c4de}.cube{float:right;font-size:5rem;color:#bca9ff;text-shadow:7px 8px #55429a;animation:float 4s ease-in-out infinite;transform-style:preserve-3d}
@keyframes float{0%,100%{transform:rotateY(-25deg) rotateZ(-12deg) translateY(0)}50%{transform:rotateY(25deg) rotateZ(8deg) translateY(-12px)}}
label{display:block;font-weight:600;margin:12px 0 5px}input,textarea{font:inherit;width:100%;max-width:100%;border-radius:12px;padding:13px;background:#11182e;color:white;border:1px solid #8177af;margin:8px 0}
textarea{min-height:110px;resize:vertical}button,.download{display:inline-block;font:inherit;font-weight:700;border-radius:12px;padding:13px 22px;background:linear-gradient(120deg,#8c70f4,#5c4bc0);color:white;border:0;cursor:pointer;text-decoration:none;margin:10px 0;box-shadow:0 8px 22px #08081788}
button:disabled{opacity:.6;cursor:wait}.panel h2{margin-top:0}.status{margin:12px 0;padding:12px;border-radius:12px;background:#151b35;color:#d8d1ff;white-space:pre-wrap}.secondary{background:#242c49;box-shadow:none;border:1px solid #696b91}.progress-wrap{margin:10px 0;padding:12px;border-radius:12px;background:#11182e;border:1px solid #55517e}.progress-wrap progress{width:100%;height:14px;accent-color:#9a86ff}.progress-label{display:block;color:#d8d1ff;font-size:.92rem;margin-top:6px}.status.error{color:#ffc6c6;border:1px solid #b65a70}.status.success{color:#baf5d0;border:1px solid #478b71}
.results{margin-top:22px}.metric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(115px,1fr));gap:10px;margin:14px 0}.metric-card{background:#202949;border:1px solid #555782;border-radius:12px;padding:12px;min-width:0}.metric-card strong{display:block;font-size:1.25rem;color:#f1eaff;overflow-wrap:anywhere}.metric-card span{display:block;color:#c6c4de;font-size:.82rem;margin-top:4px}.finding-list{padding-left:22px;line-height:1.55}.visual-card{background:#10172e;border:1px solid #424a70;border-radius:14px;padding:14px;margin:14px 0}.visual-card h4{margin:0 0 6px}.visual-card p{color:#c6c4de;line-height:1.5}.section-table{margin:12px 0 20px}.section-table h4{margin-bottom:8px}.results{margin-top:22px}.result-block{background:#141b34;border:1px solid #4e4a79;border-radius:16px;padding:16px;margin:16px 0;overflow:hidden}
.table-wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.92rem}th,td{border:1px solid #454368;padding:9px;text-align:left;white-space:nowrap}th{background:#2a2c51}img.chart{display:block;width:100%;max-width:760px;height:auto;margin:12px auto;border-radius:12px;background:white;padding:8px}
.download-area{padding:18px;border:1px solid #4b8e70;border-radius:16px;background:#142b2b;margin-top:20px}.download-area p{color:#caf6dc}
.file-note{font-size:.9rem;color:#c6c4de}@media(prefers-reduced-motion:reduce){.cube{animation:none}}
</style></head><body><main>
<section class="hero"><span class="cube">◈</span><h1>Prism Data Studio</h1><p>Upload. Analyze. Visualize. Turn your spreadsheet into a useful report.</p></section>
<style>
[hidden]{display:none!important}
.lab{position:relative;overflow:hidden;display:grid;grid-template-columns:1fr 1fr;align-items:center;gap:18px;background:radial-gradient(ellipse at 65% 40%,#37306a,#10152e 70%);border:1px solid #8174c6;border-radius:24px;padding:18px;margin:16px 0;box-shadow:0 12px 40px #090b21}
.lab svg{width:100%;max-height:250px;filter:drop-shadow(0 0 12px #7770ff55)}
.lab .orbit{transform-origin:180px 130px;animation:orbit 12s linear infinite}
.lab .scan{animation:scan 3s ease-in-out infinite alternate}
.lab .sheet{animation:sheet 3s ease-in-out infinite}
.lab .sheet.two{animation-delay:1s}.lab .sheet.three{animation-delay:2s}
.lab .bot{animation:bob 2.4s ease-in-out infinite;transform-origin:170px 100px}
.lab .beam{animation:blink 1.5s ease-in-out infinite}
@keyframes orbit{to{transform:rotate(360deg)}}@keyframes scan{to{transform:translateY(62px)}}@keyframes sheet{50%{transform:translateY(-9px)}}@keyframes bob{50%{transform:translateY(-7px)}}@keyframes blink{50%{opacity:.35}}
.lab small{color:#a7baff;letter-spacing:.15em}.lab h2{margin:6px 0}.lab p{color:#d0d1f0}.lab .chip{display:inline-block;border:1px solid #6665a0;border-radius:20px;padding:5px 10px;margin:3px;font-size:.8rem;color:#dcd9ff}
.lab.paused *{animation-play-state:paused!important}
#fileDock{display:flex;align-items:center;gap:12px;border:1px solid #6861a2;border-radius:14px;padding:12px;background:#151b35;overflow-wrap:anywhere}
#fileDock .fileicon{font-size:2rem;color:#b8a6ff}
@media(max-width:620px){.lab{grid-template-columns:1fr}.lab svg{max-height:185px}}
@media(prefers-reduced-motion:reduce){.lab *{animation:none!important}}
</style>
<section class="lab" id="agentLab" aria-label="Animated data analysis agent">
<svg viewBox="0 0 360 240" role="img" aria-label="Animated robot scanning floating data files">
<defs><linearGradient id="metal" x2=".8" y2="1"><stop stop-color="#d4d8ff"/><stop offset=".45" stop-color="#8c83e9"/><stop offset="1" stop-color="#423b86"/></linearGradient><linearGradient id="glow" x2="0" y2="1"><stop stop-color="#73eaff" stop-opacity=".8"/><stop offset="1" stop-color="#73eaff" stop-opacity="0"/></linearGradient></defs>
<ellipse cx="180" cy="208" rx="115" ry="20" fill="#111630" stroke="#7773cb"/>
<ellipse cx="180" cy="208" rx="85" ry="12" fill="none" stroke="#8c81ff" stroke-dasharray="5 8"/>
<g class="sheet"><path d="M28 65 L73 52 88 110 43 123Z" fill="#292e60" stroke="#9d9aff"/><path d="M39 76l29-8m-26 19 29-8m-26 19 29-8" stroke="#8ceaff" stroke-width="3"/></g>
<g class="sheet two"><path d="M276 43l49 12-12 62-49-12Z" fill="#343269" stroke="#ad9aff"/><path d="M283 60l28 7m-31 4 28 7m-31 4 22 6" stroke="#b8b2ff" stroke-width="3"/></g>
<g class="sheet three"><path d="M274 137l46-9 10 49-46 9Z" fill="#282d59" stroke="#8c9fff"/><path d="M285 150l28-5m-26 14 28-5m-26 14 19-4" stroke="#79e4fa" stroke-width="3"/></g>
<g class="bot"><path d="M132 139 Q130 115 153 108 L205 108 Q230 116 228 143 L220 176 Q180 195 140 176Z" fill="url(#metal)" stroke="#c1b8ff" stroke-width="2"/>
<path d="M144 120l-25 26 9 14 25-19m61-21 27 21-8 16-25-15" fill="url(#metal)" stroke="#b7aaff" stroke-width="2"/>
<rect x="133" y="47" width="94" height="69" rx="26" fill="url(#metal)" stroke="#d0c7ff" stroke-width="2"/>
<rect x="143" y="63" width="74" height="37" rx="15" fill="#121c3e"/>
<g fill="#7df4ff"><rect x="154" y="75" width="18" height="8" rx="4"/><rect x="188" y="75" width="18" height="8" rx="4"/></g>
<path d="M180 47V31" stroke="#c5baff" stroke-width="4"/><circle cx="180" cy="28" r="5" fill="#7df4ff"/>
<circle cx="180" cy="144" r="12" fill="#1c2650" stroke="#9b9dff"/><path d="M180 135l7 9-7 9-7-9Z" fill="#80efff"/>
<path d="M154 181l-6 14h24l4-12m15 0 4 12h24l-8-14" fill="url(#metal)" stroke="#b8b1ff"/></g>
<g class="beam"><path d="M144 83L79 61 86 116Z" fill="url(#glow)"/><path d="M145 83L82 87" stroke="#7df4ff" stroke-width="2"/></g>
<path class="scan" d="M35 48h55" stroke="#6df5ff" stroke-width="2" opacity=".8"/>
</svg>
<div><small>PRISM • AGENT LAB</small><h2>Data Explorer</h2><p id="agentStatus" role="status">Ready to inspect your dataset.</p><span class="chip">File scanner</span><span class="chip">ML analysis</span><button type="button" class="secondary" id="motionToggle">Pause animation</button></div>
</section>
<script>
(function(){
const lab=document.getElementById('agentLab'), msg=document.getElementById('agentStatus'), file=document.getElementById('file');
document.getElementById('motionToggle').onclick=function(){lab.classList.toggle('paused');this.textContent=lab.classList.contains('paused')?'Play animation':'Pause animation'};
file.addEventListener('change',()=>{msg.textContent=file.files[0]?'Selected: '+file.files[0].name:'Ready to inspect your dataset.'});
document.getElementById('analysisForm').addEventListener('submit',()=>{if(file.files.length)msg.textContent='Analyzing your dataset…';});
new MutationObserver(()=>{const b=document.getElementById('analyzeButton');if(!b.disabled&&file.files.length){const result=document.getElementById('results');msg.textContent=result.hidden?'Analysis finished or stopped. Check status below.':'Analysis results ready.';}}).observe(document.getElementById('analyzeButton'),{attributes:true,attributeFilter:['disabled']});
document.getElementById('clearButton').addEventListener('click',()=>{msg.textContent='Ready to inspect your dataset.'});
})();
</script>
<section class="panel"><h2>Analyze your data</h2><p class="muted">CSV, Excel, or ZIP • Maximum 100 MB • No account required</p>
<form id="analysisForm">
<input type="hidden" name="csrf_token" id="csrfToken" value="{{ csrf_token }}">
<label for="file">Choose a CSV, Excel, or ZIP file</label><input id="file" name="file" type="file" accept=".csv,.xlsx,.xls,.xlsm,.zip" required>
<label for="question">What would you like to know? (optional)</label><textarea id="question" name="question" placeholder="For fraud detection enter: Train fraud classification model and evaluate ROC-AUC"></textarea><label for="report_format">Download report as</label><select id="report_format" name="report_format"><option value="none" selected>On-screen only (no report)</option><option value="pdf">PDF</option><option value="docx">Word (.docx)</option></select>
<p class="file-note">Original files are processed in memory only. ZIP upload analyzes every supported CSV/Excel file and puts each file's results in one combined report.</p>
<div id="uploadProgress" class="progress-wrap" hidden><progress id="uploadProgressBar" max="100" value="0"></progress><span id="uploadProgressLabel" class="progress-label">Preparing upload…</span></div>
<div class="actions"><button id="analyzeButton" type="submit">Analyze</button><button id="clearButton" class="secondary" type="button">Clear file</button></div>
</form><div id="status" class="status" role="status" hidden></div>
</section>
<section id="results" class="panel results" hidden>
<h2>Analysis results</h2><p id="overview" class="muted"></p><div id="resultBlocks"></div>
<div id="downloadArea" class="download-area" hidden><h3 id="downloadTitle">Your report is ready</h3><p>This private download is available only in this browser session for up to 30 minutes, or until you return to the home page.</p><a id="downloadLink" class="download" href="#">Download report</a></div>
</section>
</main>
<script>
const form=document.getElementById('analysisForm'), btn=document.getElementById('analyzeButton');
const statusBox=document.getElementById('status'), results=document.getElementById('results');
form.addEventListener('submit',async(event)=>{
 event.preventDefault();
 const file=document.getElementById('file').files[0];
 if(!file){statusBox.hidden=false;statusBox.className='status error';statusBox.textContent='Please choose a CSV or Excel file first.';return;}
 btn.disabled=true;btn.textContent='Analyzing…';
 statusBox.hidden=false;statusBox.className='status';statusBox.textContent='Reading your file and analyzing the data…';
 results.hidden=true;
 try{
  if(file.size > 100 * 1024 * 1024){
   throw new Error('This file is larger than 100 MB. Please choose a smaller CSV, Excel, or ZIP file.');
  }
  const progressWrap=document.getElementById('uploadProgress');
  const progressBar=document.getElementById('uploadProgressBar');
  const progressLabel=document.getElementById('uploadProgressLabel');
  progressWrap.hidden=false;progressBar.value=0;progressLabel.textContent='Uploading '+file.name+'…';
  const payload=await new Promise((resolve,reject)=>{
   const xhr=new XMLHttpRequest();
   xhr.open('POST','/analyze',true);
   xhr.setRequestHeader('Accept','application/json');
   xhr.timeout=175000;
   xhr.upload.addEventListener('progress',(progressEvent)=>{
    if(progressEvent.lengthComputable){
     const percent=Math.round((progressEvent.loaded/progressEvent.total)*100);
     progressBar.value=percent;
     progressLabel.textContent=percent<100?'Uploading file… '+percent+'%':'Upload complete. Analyzing data…';
    }
   });
   xhr.addEventListener('load',()=>{
    let result;
    try{result=JSON.parse(xhr.responseText);}
    catch(_error){reject(new Error('The server returned an unreadable response (HTTP '+xhr.status+'). Refresh the page and retry with a smaller file.'));return;}
    if(xhr.status<200||xhr.status>=300||!result.ok){reject(new Error(result.error||'Analysis failed (HTTP '+xhr.status+'). Check the file and try again.'));return;}
    resolve(result);
   });
   xhr.addEventListener('error',()=>reject(new Error('The upload connection was interrupted before the server returned a response. Check your internet connection, refresh the page, and retry. Files must be 100 MB or smaller.')));
   xhr.addEventListener('timeout',()=>reject(new Error('The upload or analysis took longer than 175 seconds. Try a smaller file or split the ZIP into smaller parts.')));
   xhr.addEventListener('abort',()=>reject(new Error('The upload was cancelled. Please try again.')));
   xhr.send(new FormData(form));
  });
  progressLabel.textContent='Preparing your report…';
  document.getElementById('overview').textContent=payload.overview;
  const container=document.getElementById('resultBlocks');container.replaceChildren();
  if(payload.dashboard)renderVaccinationDashboard(payload.dashboard,container);
  for(const dataset of payload.datasets){
   const fileBlock=document.createElement('article');fileBlock.className='result-block';
   const fileHeading=document.createElement('h3');fileHeading.textContent=dataset.name;fileBlock.appendChild(fileHeading);
   const fileSummary=document.createElement('p');fileSummary.className='muted';fileSummary.textContent=dataset.executive_summary;fileBlock.appendChild(fileSummary);
   const metricGrid=document.createElement('div');metricGrid.className='metric-grid';
   for(const metric of dataset.metrics){
    const card=document.createElement('div');card.className='metric-card';
    const value=document.createElement('strong');value.textContent=metric.value;
    const label=document.createElement('span');label.textContent=metric.label;
    card.append(value,label);metricGrid.appendChild(card);
   }
   fileBlock.appendChild(metricGrid);
   const findingsTitle=document.createElement('h4');findingsTitle.textContent='Key findings';fileBlock.appendChild(findingsTitle);
   const findingsList=document.createElement('ul');findingsList.className='finding-list';
   for(const finding of dataset.findings){const li=document.createElement('li');li.textContent=finding;findingsList.appendChild(li);}
   fileBlock.appendChild(findingsList);
   const profileTitle=document.createElement('h4');profileTitle.textContent='Data quality & column profile';fileBlock.appendChild(profileTitle);
   const profileNote=document.createElement('p');profileNote.className='muted';profileNote.textContent=dataset.quality.missing_cells.toLocaleString()+' missing cells ('+dataset.quality.missing_pct+'%) · '+dataset.quality.duplicates.toLocaleString()+' duplicate rows';fileBlock.appendChild(profileNote);
   const addTableSection=(title,html)=>{
    if(!html||html.indexOf('<tr')<0)return;
    const section=document.createElement('div');section.className='section-table';
    const heading=document.createElement('h4');heading.textContent=title;section.appendChild(heading);
    const wrap=document.createElement('div');wrap.className='table-wrap';wrap.innerHTML=html;section.appendChild(wrap);fileBlock.appendChild(section);
   };
   addTableSection('Column profile',dataset.profile_html);
   addTableSection('Numeric measures',dataset.numeric_summary_html);
   addTableSection('Category breakdown',dataset.categorical_summary_html);
   addTableSection('Potential class/group balance',dataset.class_summary_html);
   addTableSection('Notable numeric relationships',dataset.correlation_summary_html);
   if(dataset.visuals.length){
    const visualsTitle=document.createElement('h4');visualsTitle.textContent='Visual analysis';fileBlock.appendChild(visualsTitle);
    for(const visual of dataset.visuals){
     const visualCard=document.createElement('div');visualCard.className='visual-card';
     const heading=document.createElement('h4');heading.textContent=visual.title;visualCard.appendChild(heading);
     const img=document.createElement('img');img.className='chart';img.alt=visual.title;img.src='data:image/png;base64,'+visual.image;visualCard.appendChild(img);
     const caption=document.createElement('p');caption.textContent=visual.caption;visualCard.appendChild(caption);
     fileBlock.appendChild(visualCard);
    }
   }
   if(dataset.question_results.length){
    const questionHeading=document.createElement('h4');questionHeading.textContent='Question-focused analysis';fileBlock.appendChild(questionHeading);
    for(const item of dataset.question_results){
     const heading=document.createElement('h5');heading.textContent=item.title;fileBlock.appendChild(heading);
     const tableWrap=document.createElement('div');tableWrap.className='table-wrap';tableWrap.innerHTML=item.table_html;fileBlock.appendChild(tableWrap);
    }
   }
   if(dataset.model){
    const m=dataset.model, section=document.createElement('div');section.className='visual-card';
    const h=document.createElement('h4');h.textContent='Predictive model';section.appendChild(h);
    if(m.error){const p=document.createElement('p');p.textContent=m.error;section.appendChild(p);}
    else{
     const ul=document.createElement('ul');ul.className='finding-list';
     for(const line of m.lines){const li=document.createElement('li');li.textContent=line;ul.appendChild(li);}section.appendChild(ul);
     const canvas=document.createElement('canvas');canvas.width=480;canvas.height=300;canvas.style.maxWidth='100%';canvas.setAttribute('aria-label','ROC curve, AUC '+m.auc.toFixed(4));section.appendChild(canvas);
     const ctx=canvas.getContext('2d'), left=52, top=22, w=400, h=220;
     ctx.fillStyle='#fff';ctx.fillRect(0,0,480,300);ctx.strokeStyle='#999';ctx.strokeRect(left,top,w,h);
     ctx.fillStyle='#222';ctx.font='13px sans-serif';ctx.fillText('ROC curve (AUC '+m.auc.toFixed(4)+')',left,15);
     ctx.fillText('False positive rate',left+130,282);ctx.fillText('True positive rate',4,top+12);
     ctx.setLineDash([5,5]);ctx.beginPath();ctx.moveTo(left,top+h);ctx.lineTo(left+w,top);ctx.stroke();ctx.setLineDash([]);
     ctx.strokeStyle='#5744c4';ctx.lineWidth=2;ctx.beginPath();m.roc.forEach((p,i)=>{const x=left+p[0]*w,y=top+h-p[1]*h;if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
     ctx.fillStyle='#222';ctx.fillText('0',left-10,top+h+15);ctx.fillText('1',left+w-4,top+h+15);
     const details=document.createElement('details'), summary=document.createElement('summary');summary.textContent='Score a new transaction';details.appendChild(summary);
     const fields=[];
     for(const col of m.columns){const label=document.createElement('label');label.textContent=col;const input=document.createElement('input');input.type='number';input.step='any';input.placeholder='Leave blank for median';label.appendChild(input);details.appendChild(label);fields.push(input);}
     const score=document.createElement('button');score.type='button';score.textContent='Predict';const out=document.createElement('p');
     score.addEventListener('click',async()=>{score.disabled=true;try{
      const response=await fetch('/predict',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':document.getElementById('csrfToken').value},body:JSON.stringify({model:m.id,values:fields.map(x=>x.value===''?null:Number(x.value))})});
      const data=await response.json();if(!response.ok)throw new Error(data.error||'Prediction failed');out.textContent='Prediction: '+data.prediction+' | Model score: '+data.score+'% (not a calibrated probability).';
     }catch(e){out.textContent=e.message;}finally{score.disabled=false;}});
     details.append(score,out);section.appendChild(details);
    }fileBlock.appendChild(section);
   }
   container.appendChild(fileBlock);
  }
  const downloadLink=document.getElementById('downloadLink');
  document.getElementById('downloadArea').hidden=!payload.download_url;
  if(payload.download_url){
  downloadLink.href=payload.download_url;
  downloadLink.download=payload.download_name;
  downloadLink.textContent='Download '+payload.download_label;
  document.getElementById('downloadTitle').textContent=payload.download_label+' report is ready';
  }
  results.hidden=false;statusBox.className='status success';statusBox.textContent='Analysis complete.'+(payload.download_url?' Report download is ready.':' Results are shown below.');
  results.scrollIntoView({behavior:'smooth',block:'start'});
 }catch(error){
  statusBox.className='status error';statusBox.textContent=error.message;
 }finally{document.getElementById('uploadProgress').hidden=true;btn.disabled=false;btn.textContent='Analyze';}
});
document.getElementById('clearButton').addEventListener('click',async()=>{
 const clearButton=document.getElementById('clearButton');
 clearButton.disabled=true;
 try{
  const token=document.getElementById('csrfToken').value;
  const response=await fetch('/clear',{method:'POST',headers:{'X-CSRF-Token':token}});
  const payload=await response.json().catch(()=>({ok:false}));
  if(!response.ok||!payload.ok)throw new Error(payload.error||'Could not clear this session. Refresh the page and try again.');
  form.reset();
  document.getElementById('uploadProgress').hidden=true;
  document.getElementById('uploadProgressBar').value=0;
  results.hidden=true;
  statusBox.hidden=true;
  statusBox.textContent='';
  document.getElementById('downloadArea').hidden=true;
 }catch(error){
  statusBox.hidden=false;statusBox.className='status error';statusBox.textContent=error.message;
 }finally{
  clearButton.disabled=false;
 }
});
</script><script src="/static/vaccination.js"></script></body></html>"""

def clean_old_reports():
    now = time.time()
    for key, item in list(REPORT_CACHE.items()):
        if now - item["created"] > REPORT_TTL_SECONDS:
            REPORT_CACHE.pop(key, None)
    def cache_size():
        return sum(len(item["content"]) for item in REPORT_CACHE.values())

    while len(REPORT_CACHE) > MAX_CACHED_REPORTS or cache_size() > MAX_CACHED_REPORT_BYTES:
        oldest = min(REPORT_CACHE, key=lambda k: REPORT_CACHE[k]["created"])
        REPORT_CACHE.pop(oldest, None)

@app.before_request
def log_analysis_request():
    if request.path == "/analyze":
        app.logger.info("Analysis request received; content_length=%s", request.content_length)


@app.get("/")
def home():
    # Visiting the home page clears this browser's previous private report.
    old_id = session.pop("report_id", None)
    if old_id:
        REPORT_CACHE.pop(old_id, None)
    session["csrf_token"] = secrets.token_urlsafe(32)
    return render_template_string(PAGE, csrf_token=session["csrf_token"])

@app.get("/healthz")
def health():
    return "ok", 200

@app.post("/clear")
def clear():
    csrf_token = session.get("csrf_token", "")
    submitted_token = request.headers.get("X-CSRF-Token", "")
    if not csrf_token or not submitted_token or not secrets.compare_digest(csrf_token, submitted_token):
        return jsonify(ok=False, error="Your page session expired. Refresh the page and try again."), 400
    previous = session.pop("report_id", None)
    if previous:
        REPORT_CACHE.pop(previous, None)
    session.pop("browser_key", None)
    session.modified = True
    return jsonify(ok=True), 200



@app.errorhandler(413)
def upload_too_large(_error):
    return jsonify(ok=False, error="Upload is too large. Maximum file size is 100 MB."), 413

@app.post("/analyze")
def analyze():
    # A new analysis attempt always invalidates the previous temporary report.
    previous = session.pop("report_id", None)
    if previous:
        REPORT_CACHE.pop(previous, None)

    csrf_token = session.get("csrf_token", "")
    submitted_token = request.form.get("csrf_token", "")
    if not csrf_token or not submitted_token or not secrets.compare_digest(csrf_token, submitted_token):
        return jsonify(ok=False, error="Your page session expired. Refresh the page and try again."), 400

    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename:
        return jsonify(ok=False, error="Please choose a CSV, Excel, or ZIP file first."), 400

    safe_name = secure_filename(uploaded.filename) or "uploaded-data"
    suffix = safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else ""
    if suffix not in {"csv", "xlsx", "xls", "xlsm", "zip"}:
        return jsonify(ok=False, error="Unsupported file type. Upload CSV, XLSX, XLSM, XLS, or ZIP."), 400

    try:
        source_datasets = load_uploaded_datasets(uploaded)
        question = request.form.get("question", "").strip()[:2000]
        report_format = request.form.get("report_format", "pdf").strip().lower()
        if report_format not in {"none", "pdf", "docx"}:
            raise ValueError("Choose PDF or Word as the report format.")

        interactive_dashboard = dashboard(source_datasets)
        analyzed = []
        public_datasets = []
        remaining_charts = 0 if interactive_dashboard else 6
        models = {}
        for filename, df in source_datasets:
            budget = min(2, remaining_charts) if len(source_datasets) > 1 else remaining_charts
            analysis = build_dataset_analysis(filename, df, question, chart_budget=budget)
            predictive = train_binary(df, question)
            model_public = None
            if predictive:
                if "error" in predictive:
                    analysis["findings"].insert(0, predictive["error"])
                    model_public = {"error": predictive["error"]}
                else:
                    model_id = str(len(models))
                    models[model_id] = predictive
                    analysis["findings"] = predictive["lines"] + analysis["findings"]
                    model_public = {"id": model_id, "columns": predictive["columns"], "lines": predictive["lines"], "roc": predictive["roc"], "auc": predictive["auc"]}
            remaining_charts -= sum(len(group) for group in analysis["visuals"].values())
            analyzed.append((filename, df, analysis))

            visuals = []
            for visual in analysis["visuals"].values():
                for item in visual:
                    visuals.append({
                        "title": item["title"],
                        "caption": item["caption"],
                        "image": base64.b64encode(item["image"]).decode("ascii")
                    })

            question_results = []
            for title, table in analysis["question_results"]:
                question_results.append({
                    "title": str(title),
                    "table_html": table.head(100).to_html(index=True, escape=True, border=0)
                })

            public_datasets.append({
                "name": filename,
                "model": model_public,
                "rows": int(analysis["rows"]),
                "columns": int(analysis["columns"]),
                "missing": int(analysis["missing"]),
                "executive_summary": analysis["executive_summary"],
                "metrics": analysis["metrics"],
                "findings": analysis["findings"],
                "quality": analysis["quality"],
                "profile_html": analysis["profile"].to_html(index=False, escape=True, border=0),
                "numeric_summary_html": analysis["numeric_summary"].to_html(index=False, escape=True, border=0),
                "categorical_summary_html": analysis["categorical_summary"].to_html(index=False, escape=True, border=0),
                "class_summary_html": analysis["class_summary"].to_html(index=False, escape=True, border=0),
                "correlation_summary_html": analysis["correlation_summary"].to_html(index=False, escape=True, border=0),
                "visuals": visuals,
                "question_results": question_results
            })

        # Only the generated report is held temporarily in RAM; original files are never persisted.
        if report_format == "pdf":
            report_bytes = report_many(analyzed, question)
            report_mimetype = "application/pdf"
            download_name = "prism-analysis-report.pdf"
            download_label = "PDF"
        elif report_format == "docx":
            report_bytes = report_many_word(analyzed, question)
            report_mimetype = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            download_name = "prism-analysis-report.docx"
            download_label = "Word"

        else:
            report_bytes = b""
            report_mimetype = "application/octet-stream"
            download_name = ""
            download_label = ""

        if len(report_bytes) > MAX_SINGLE_REPORT_BYTES:
            raise ValueError("The generated report is larger than the 10 MB download limit. Please use fewer or smaller spreadsheets.")
        clean_old_reports()
        browser_key = session.get("browser_key")
        if not browser_key:
            browser_key = str(uuid.uuid4())
            session["browser_key"] = browser_key
        report_id = str(uuid.uuid4())
        REPORT_CACHE[report_id] = {
            "owner": browser_key, "content": report_bytes, "mimetype": report_mimetype,
            "download_name": download_name, "created": time.time(), "models": models
        }
        session["report_id"] = report_id
        clean_old_reports()
        session.modified = True

        total_rows = sum(item["rows"] for item in public_datasets)
        overview = f"{len(public_datasets)} file(s) analyzed · {total_rows:,} total rows"
        return jsonify(
            ok=True, overview=overview, datasets=public_datasets, dashboard=interactive_dashboard,
            download_url=f"/download/{report_id}" if report_format != "none" else None, download_name=download_name,
            download_label=download_label
        )
    except ValueError as exc:
        app.logger.info("Upload or analysis rejected: %s", str(exc)[:250])
        return jsonify(ok=False, error=str(exc)[:300]), 400
    except Exception:
        app.logger.exception("Structured report generation failed")
        return jsonify(ok=False, error="The structured analysis report could not be generated. Check the file format and try again with a smaller dataset."), 400

@app.get("/download/<report_id>")
def download(report_id):
    clean_old_reports()
    browser_key = session.get("browser_key")
    report_id_in_session = session.get("report_id")
    item = REPORT_CACHE.get(report_id)
    if not item or not browser_key or report_id_in_session != report_id or item["owner"] != browser_key:
        abort(404)
    return send_file(io.BytesIO(item["content"]), mimetype=item["mimetype"], as_attachment=True, download_name=item["download_name"])

@app.post("/predict")
def predict():
    token = session.get("csrf_token", "")
    supplied = request.headers.get("X-CSRF-Token", "")
    if not token or not supplied or not secrets.compare_digest(token, supplied):
        return jsonify(error="Session expired. Analyze the file again."), 403
    clean_old_reports()
    item = REPORT_CACHE.get(session.get("report_id"))
    if not item or item["owner"] != session.get("browser_key"):
        return jsonify(error="Report expired. Analyze the file again."), 404
    body = request.get_json(silent=True) or {}
    model = item.get("models", {}).get(str(body.get("model", "")))
    if not model:
        return jsonify(error="Model not found."), 404
    try:
        import pandas as pd
        import math
        values = body.get("values")
        if not isinstance(values, list) or len(values) != len(model["features"]):
            raise ValueError()
        values = [float("nan") if v is None else float(v) for v in values]
        if any(math.isinf(v) for v in values):
            raise ValueError()
        row = pd.DataFrame([values], columns=model["features"])
        score = float(model["model"].predict_proba(row)[0, 1])
        return jsonify(score=round(score * 100, 2), prediction=("Fraud" if score >= 0.5 else "Genuine") if model["positive"].lower() in {"1", "fraud", "fraudulent", "true", "yes"} else ("Positive (" + model["positive"] + ")" if score >= 0.5 else "Negative"))
    except (ValueError, TypeError, OverflowError):
        return jsonify(error="Enter valid numeric values."), 400
