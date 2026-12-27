from pathlib import Path
from playwright.sync_api import sync_playwright,expect
import os
os.environ['PYTHONUTF8']='1'
p=Path('development/work/browser-fixture61.html').resolve()
with sync_playwright() as x:
    b=x.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])
    page=b.new_page()
    page.goto(p.as_uri())
    page.wait_for_function("document.title.startsWith('RC61-PASS:') || document.title.startsWith('RC61-FAIL:')",timeout=45000)
    print(page.title(),flush=True)
    assert page.title().startswith('RC61-PASS:'),page.title()
    b.close()

# Test RC62's new real DOM against synthetic incident data only.
old_post='<script>'+p.with_name('browser_assert61.js').read_text()+'</script>'
html=p.read_text()
assert old_post in html
mock="""<script>
window.ordFixture62 = {candidate:false, saved:false};
const oldFetch62=window.fetch;
window.fetch=async (url,opts={})=>{
 const path=new URL(url,'https://fixture.invalid').pathname;
 const response=obj=>new Response(JSON.stringify(obj),{status:200,headers:{'Content-Type':'application/json'}});
 if(path==='/api/ordinance62')return response({
  state:'completed',token:'fixture-token',digest:'fixture-digest',finished:'2026-12-27T18:00:00Z',
  coverage:{scored:4,inventory:4,visible:3,other_or_protected:1,unavailable:0},
  positive:48000*1800,
  incidents:ordFixture62.candidate?[{id:'one',kind:'continuous',start:0,end:48000*1800,span:48000*1800,positive:48000*1200,verified_positive:0,contributors:1,reviews:{pending:1}}]:[]
 });
 if(path==='/api/ordinance62/queue')return response({digest:'fixture-digest',offset:0,total:1,next_offset:null,items:[{ticket:'fixture-ticket',audio:window.fixtureAudio61,start:0,end:5,intervals:[[1,2]],decision:'pending'}]});
 if(path==='/api/ordinance62/review'){
  const body=JSON.parse(opts.body);if(opts.method!=='POST'||opts.headers['X-BarkMonitor-Token']!=='fixture-token'||body.ticket!=='fixture-ticket'||body.decision!=='valid')throw Error('Incorrect incident review route');
  ordFixture62.saved=true;return response({ok:true,decision:'valid'});
 }
 return oldFetch62(url,opts);
}
</script>"""
target=p.with_name('browser-fixture62.html')
target.write_text(html.replace(old_post,'').replace('</head>',mock+'</head>',1))
with sync_playwright() as x:
    b=x.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])
    page=b.new_page()
    page.goto(target.as_uri())
    expect(page.locator('#ord62Rows')).to_contain_text('No qualifying AI candidate',timeout=10000)
    assert page.locator('#ord62Rows button').count()==0
    page.evaluate("ordFixture62.candidate=true")
    page.locator('#ord62Refresh').click()
    expect(page.locator('#ord62Rows')).to_contain_text('30-minute continuous candidate')
    page.get_by_role('button',name='Validate contributing recordings').click()
    expect(page.locator('#ord62Clips')).to_contain_text('AI-marked intervals')
    page.locator('#ord62Clips audio').evaluate('(audio)=>audio.load()')
    page.wait_for_function("document.querySelector('#ord62Clips audio').readyState>=1")
    assert page.locator('#ord62Clips audio').evaluate('(audio)=>audio.duration')==5
    page.locator('#ord62Clips').get_by_role('button',name='1.00–2.00 s').click()
    page.wait_for_function("document.querySelector('#ord62Clips audio').currentTime>=1")
    page.get_by_role('button',name='All marked intervals: target dog').click()
    expect(page.locator('#ord62Clips')).to_contain_text('Review saved: valid')
    assert page.evaluate('ordFixture62.saved')
    page.locator('#ord62Close').click()
    expect(page.locator('#ord62Review')).to_be_hidden()
    print('RC62 real Chromium incident candidate, playback, save and close passed',flush=True)
    b.close()
