from pathlib import Path
import re,json
root=Path.cwd()
f=root/'frontend'
out=root/'docs/case-review/browser-capture'
out.mkdir(exist_ok=True)
data=json.loads((f/'research-data.json').read_text(encoding='utf-8'))
read=lambda name:(f/name).read_text(encoding='utf-8')
base=read('index.html')
base=re.sub(r'<link rel="stylesheet"[^>]+>',lambda m:'<style>'+read('styles.css')+'</style>',base)
base=re.sub(r'<script defer[^>]+></script>','',base)
app=read('app.js')
# Only change nonvisual routing/auto polling in the offline capture copy.
app=app[:app.rfind('\nrender();')]+'''
researchDataPromise=Promise.resolve(window.__captureData);
document.querySelector('[data-route="experiments"]').classList.add('active');
renderForecastExperiments(app);
queueMicrotask(()=>{const chart=document.querySelector('[data-chart-h]'); if(chart){chart.value='20';chart.dispatchEvent(new Event('change'));}});
'''
for c in data['cases']:
    code=c['code']
    # Selection parameter is derived from actual URL search in the original view.
    scripts='<script>window.__captureData='+json.dumps(data,ensure_ascii=True).replace('</','<\\/')+';</script>'
    for name in ['research.js','forecast.js']: scripts+='<script>'+read(name)+'</script>'
    scripts+='<script>'+app+'</script>'
    (out/f'page_{code}.html').write_text(base.replace('</body>',scripts+'</body>'),encoding='utf-8')
print(out)