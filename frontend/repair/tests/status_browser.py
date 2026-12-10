import json, os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
x=json.loads(Path(os.environ['CRM_QA_SESSION_FILE']).read_text())
with sync_playwright() as p:
 b=p.chromium.launch(executable_path='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
 c=b.new_context(viewport={'width':1440,'height':1000});c.add_cookies([x['cookie']]);page=c.new_page()
 page.goto(f'http://127.0.0.1:8034/crm/workspace/tehsfera/repair/react/orders/{x["order"]}/',wait_until='networkidle')
 page.locator('#repair-status-trigger').click()
 print(page.get_by_role('menu').inner_text(),flush=True)
 with page.expect_response(lambda r:'/status/' in r.url and r.request.method=='POST') as sent:
  page.get_by_role('menuitem',name='Диагностика',exact=True).click()
 print('status response',sent.value.status,sent.value.text(),flush=True)
 expect(page.locator('#repair-status-trigger')).to_contain_text('Диагностика')
 page.reload(wait_until='networkidle')
 expect(page.locator('#repair-status-trigger')).to_contain_text('Диагностика')
 print('React update and reload persistence OK',flush=True)
 page.screenshot(path=os.environ.get('CRM_QA_SCREENSHOT', '/private/tmp/status-fixed-desktop.png'))
 b.close()
