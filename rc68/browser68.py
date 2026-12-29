"""Real Chromium, exact candidate markup and script; no live Mac access."""
import sys, json
from playwright.sync_api import sync_playwright, expect
from integration68 import d
script=d.AI_CURRENT_JS[d.AI_CURRENT_JS.rindex(";(()=>{const btn=document.getElementById('m68Run')"):]
html='<html><body>'+d.AI_CURRENT_MARKUP+'<script>'+script+'</script></body></html>'
with sync_playwright() as pw:
    browser=pw.chromium.launch();page=browser.new_page();posts=[];status={'state':'not_started'}
    def route(r):
        path=r.request.url.removeprefix('http://maintenance.invalid')
        if path=='/':return r.fulfill(status=200,content_type='text/html',body=html)
        if path=='/api/ai-management/status':return r.fulfill(json={'token':'fixture-token'})
        if path=='/api/ai-management/maintenance68/status':return r.fulfill(json=status)
        if path=='/api/ai-management/maintenance68/run':
            assert r.request.method=='POST' and r.request.post_data=='{}' and r.request.headers['x-barkmonitor-management-token']=='fixture-token'
            posts.append(path);status.update(state='completed',latest_successful_report={'state':'observed_not_certified','production_ready':False});return r.fulfill(status=202,json={'ok':True})
        r.abort()
    page.route('http://maintenance.invalid/**',route);page.goto('http://maintenance.invalid/')
    expect(page.get_by_role('heading',name='Gen2 evidence preflight')).to_be_visible()
    btn=page.get_by_role('button',name='Approve & verify Gen2 evidence');expect(btn).to_be_enabled()
    page.once('dialog',lambda x:x.dismiss());btn.click();assert not posts
    page.once('dialog',lambda x:x.accept());btn.click()
    expect(page.locator('#m68State')).to_contain_text('cutoff not certified')
    expect(page.locator('#m68Report')).to_contain_text('observed_not_certified')
    assert len(posts)==1;browser.close()
print('Browser verified: exact one local approval, cancel sends no request, report never claims certification.')
