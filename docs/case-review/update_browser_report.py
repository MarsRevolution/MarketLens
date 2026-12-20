from pathlib import Path
import re, base64, zipfile
from PIL import Image
root=Path(__file__).resolve().parents[2]
out=root/'docs/case-review'
cap=out/'browser-capture'
report=out/'MarketLens_历史案例与分析.html'
archive=out/'MarketLens_案例截图及分析.zip'
codes=['000001','300750','600036','600519','601318']
# Keep the original analysis and tables; replace only images and their provenance.
source=report.read_text(encoding='utf-8')
sections=list(re.finditer(r'<section class="case">.*?</section>',source,re.S))
assert len(sections)==5
results=[]
for code in codes:
    im=Image.open(cap/f'full_{code}.png').convert('RGB')
    assert im.size==(1440,4400)
    # Locate the bottom of the original panel; remove the blank viewport space.
    x=130
    ys=[y for y in range(1350,4200) if im.getpixel((x,y))==(20,20,22)]
    assert ys and max(ys)>2300,(code,ys[-10:])
    end=max(ys)+20
    full=out/f'Browser_{code}_Full.png'
    overview=out/f'Browser_{code}_Forecast.png'
    intel=out/f'Browser_{code}_Events.png'
    im.crop((0,0,1440,end)).save(full,optimize=True)
    im.crop((0,0,1440,1320)).save(overview,optimize=True)
    im.crop((0,1319,1440,end)).save(intel,optimize=True)
    results.append((code,full,overview,intel))
    print(code,'panel bottom',end)
def url(f): return 'data:image/png;base64,'+base64.b64encode(f.read_bytes()).decode()
for code,full,overview,intel in results:
    pattern=rf'(<section class="case"><h2>[^<]* <span>{code}</span></h2><h3>.*?</h3>)<img [^>]+><p class="caption">.*?</p>'
    replacement=lambda m:m.group(1)+f'<img src="{url(overview)}" alt="{code} 浏览器截图 预测路径"><p class="caption">图1：项目历史案例页面实际浏览器渲染截图（T+20 预测路径与四周期概率表）。</p><img src="{url(intel)}" alt="{code} 浏览器截图 事件贡献"><p class="caption">图2：同一页面的预测解释与事件贡献（T+5，完整情报列表）。</p>'
    source,n=re.subn(pattern,replacement,source,flags=re.S)
    assert n==1,(code,n)
source=source.replace('报告为真实数据静态绘图，不是浏览器页面实拍。','截图由 Edge 实际渲染项目原始 HTML、CSS 和 JS 生成，使用离线历史缓存，图表选择 T+20、事件贡献选择 T+5；没有重新设计样式或重新绘制模型数据。页面为离线回放而非实时在线服务，不包含浏览器地址栏。')
report.write_text(source,encoding='utf-8')
assert source.count('data:image/png;base64,')==10
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    z.write(report,report.name)
    for code,full,overview,intel in results:
        for file in (full,overview,intel): z.write(file,'Browser_Screenshots/'+file.name)
    z.write(root/'frontend/research-data.json','research-data.json')
with zipfile.ZipFile(archive) as z:
    assert z.testzip() is None
    print('ZIP:',len(z.namelist()),'entries')
print('report',report.stat().st_size,'zip',archive.stat().st_size)