"""Chromium tests actual root dashboard markup and exact candidate status panel.
Fixture routes only; no live Mac, private data or mutation. Tests desktop/mobile.
"""
import sys,json
from playwright.sync_api import sync_playwright,expect
from integration69_draft import d
script=d.AI_CURRENT_JS[d.AI_CURRENT_JS.rindex(';(()=>{const state=document.getElementById(\'m68State\')'):]
html='<html><head><meta charset="utf-8"></head><body>'+d.AI_CURRENT_MARKUP+'<script>'+script+'</script></body></html>'
with sync_playwright() as pw:
    b=pw.chromium.launch()
    for width,height in [(1440,950),(390,844)]:
        page=b.new_page(viewport={'width':width,'height':height});posts=[]
        def route(r):
            path=r.request.url.removeprefix('http://maintenance.invalid')
            if r.request.method!='GET':posts.append(path);return r.abort()
            if path=='/':return r.fulfill(status=200,content_type='text/html; charset=utf-8',body=d.HTML)
            if path=='/ai-management':return r.fulfill(status=200,content_type='text/html; charset=utf-8',body=html)
            if path=='/api/ai-management/maintenance68/status':return r.fulfill(json={'state':'failed','stage':'integrity','failure_code':'deadline','current_report':None,'previous_report':{'schema':1}})
            return r.fulfill(json={})
        page.route('http://maintenance.invalid/**',route);page.goto('http://maintenance.invalid/')
        link=page.locator('.workspaceNav').get_by_role('link',name='AI development',exact=True);expect(link).to_be_visible();link.click()
        expect(page).to_have_url('http://maintenance.invalid/ai-management')
        expect(page.get_by_role('heading',name='Gen2 evidence preflight')).to_be_visible()
        expect(page.locator('#m68State')).to_contain_text('failed · integrity · deadline')
        expect(page.locator('#m68Report')).to_contain_text('Previous report is not linked')
        expect(page.locator('#m69NoRetry')).to_be_visible();assert not posts,posts
        page.close()
    b.close()
print('RC69 exact main navigation to status-first draft, desktop/mobile, no POSTs: passed')
