"""Mount actual CT panes with a synthetic backend. No patient data."""
from playwright.sync_api import sync_playwright
from pathlib import Path
import os
root=Path(__file__).resolve().parents[1]/'prototype'
panel=(root/'renderer.template.html').read_text().split('<details id="med-review"')[1].split('</details>')[0]
with sync_playwright() as w:
 b=w.chromium.launch(executable_path=os.environ.get('CHROME') or None,args=['--no-sandbox'])
 page=b.new_page()
 errors=[]
 page.on('pageerror',lambda e:errors.append(str(e)))
 page.on('console',lambda m: print(m.text[:160]) if m.type=='error' else None)
 page.set_content('<div id="root"></div><details open id="med-review"'+panel+'</details>')
 page.add_script_tag(path=str(root/'ct_panes.js'))
 page.evaluate("""()=>{
 const meta={affine:[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]],shape:[21,21,21],spacing_mm:[1,1,1],memory_order:'x fastest'};
 const ct=new Int16Array(9261).fill(-800),mask=new Uint8Array(9261);
 let indices=[4629,4630,4631,4651,4609,5071,4189];
 for(const i of indices)ct[i]=60;
 mask[0]=2;mask[5+5*21+5*441]=1;
 window.fetch=async u=>new Response(u.endsWith('/ct')?ct:u.endsWith('/masks')?mask:
 JSON.stringify(u.endsWith('meta')?meta:u.endsWith('mediastinal')?{...meta,components:[{indices,peak:4630}]}:{bridges:[]}));
 window.CtCandidates={create:()=>({setItems(){},draw(){},mount(){},setContours(){}})};
 window.setVariant=v=>window.target=v;
 window.api=CtPanes.mount({rootEl:document.getElementById('root'),caseId:'demo',airway:{candidates:[],edges:[]},getCtView:()=>'feet',sharedPos:CtPanes.createSharedPosition(null),isViewActive:()=>true});
}""")
 page.wait_for_timeout(250)
 page.click('#med-scan')
 page.select_option('#med-list',index=1,timeout=3000)
 print(page.inner_text('#med-state'))
 assert '7 voxels' in page.inner_text('#med-state')
 page.check('#med-check')
 page.click('#med-show')
 assert page.evaluate('target===1 && api.lnSupport([5,5,5],3) && !api.lnSupport([0,0,0],3) && !api.lnSupport([5,5,5],1)')
 page.click('#med-clear')
 page.click('#med-grow')
 print(page.inner_text('#med-state'))
 assert '7 voxels' in page.inner_text('#med-state')
 assert page.is_disabled('#med-show')
 assert not errors,errors
 print('CT review passed')
