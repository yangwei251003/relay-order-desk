// The operator view never receives checkout proofs or bearer codes.
let report, scopeFilter='all', typeFilter='all', tracked=[], reportSeq=0, demoNonce
function opsBtn(a,text,cls='link',value=''){
 return '<button data-ops="'+a+'" data-id="'+value+'" class="'+cls+'">'+text+'</button>'
}
function download(name,content,type){
 const link=document.createElement('a')
 link.href=URL.createObjectURL(new Blob([content],{type}));link.download=name;link.click()
 setTimeout(()=>URL.revokeObjectURL(link.href),2000)
}
function receiptText(o){
 if(o.status==='refunded')return '<p>本单权益已撤回，原回执仅供核对。</p>'
 if(o.sku==='api')return '<p>到账记录已写入测试组织，仅在本地有效。无需再兑换或提供凭据。</p>'
 return '<p class="tip">'+(o.sku==='credit'?'点数计入测试组织，无需再兑换或交出密钥。':'测试个人账号已记录套餐和到期日，不开自动续费。')+' 不涉及真实官方服务。</p>'
}
function inboxRender(){
 const cards=Object.entries(shop.targets.api).concat(Object.entries(shop.targets.plus)).map(([id,name])=>{
   const g=shop.accounts[id], credit=id.startsWith('org')
   const val=credit?usd((g?.sku==='api'?g.balance:0)*100):g?.expires&&g.sku!=='seat'?(Date.now()/1000>g.expires?'已过期':product(g.sku).name):'暂无订阅'
   return '<article class="account"><small>'+name+'</small><b>'+val+'</b><small>'+(g&&!product(g.sku).legacy?(credit?'有效预付余额 · USD':date(g.expires)+' 到期'):'等待首次交付')+'</small></article>'
 }).join('')
 const list=shop.inbox.map(d=>{
   const name=shop.targets[d.sku][d.target]
   const val=d.status==='refunded'?'本单已撤回':d.sku==='api'?'原单入账后 '+usd(d.balance*100)+' · 有效至 '+date(d.expires):d.balance!==null?'入账后 '+d.balance+' 旧点':'本次到期日 '+date(d.expires)
   return '<section class="delivery"><div><small>'+date(d.applied)+' '+time(d.applied)+' · '+d.oid+'</small><b>'+product(d.sku).name+' · '+d.qty+' '+product(d.sku).unit+'</b> '+(d.viewed===null&&d.issued?'<span class="newtag">新</span>':'')+'</div><div>'+name+'<small>'+val+'</small></div><div>'+badge(d)+'</div><div class="op-actions">'+opsBtn('show','查看详情','link',d.oid)+opsBtn('receipt','下载回执','',d.oid)+'</div></section>'
 }).join('')
 root.innerHTML=head('交付中心','按已核实的入账记录更新。仅本地模拟，回执不具备官方兑换效力。','<button data-a="refresh">刷新记录</button>')+
 '<div class="account-grid">'+cards+'</div><section class="panel recent"><div class="split"><h2>交付记录</h2><a class="link" href="#orders">全部订单 →</a></div>'+
 (list||'<div class="empty">还没有到账的订单。<a href="#shop">去模拟下单 →</a></div>')+'</section>'
}
function risk(row){return ['review','collection','requested'].includes(row.status)}
function filterRows(){
 return report.rows.filter(r=>(typeFilter==='all'||r.channel===typeFilter)&&
  (scopeFilter==='all'||(scopeFilter==='risk'&&risk(r))||(scopeFilter==='open'&&(transient.has(r.status)||['binding','verified'].includes(r.status)))||
   (scopeFilter==='ok'&&r.net>0)||(scopeFilter==='batch'&&tracked.includes(r.id))))
}
function filterOps(){
 if(!$('#opsRows')||!report)return
 typeFilter=$('#category').value; scopeFilter=$('#phase').value
 const rows=filterRows()
 $('#count').textContent=rows.length+' 笔'
 $('#opsRows').innerHTML=rows.map(r=>
   '<button class="oprow" data-ops="audit" data-id="'+r.id+'"><span><b>'+product(r.sku).name+' · '+r.qty+product(r.sku).unit+'</b><small class="mono">'+r.id+'</small></span>'+
   '<span>'+ (shop.targets[r.sku][r.subject]||'待核验')+'<small>'+date(r.created)+' '+time(r.created)+'</small></span>'+
   '<span>'+badge(r)+'</span><span>'+amount(r.net)+'<small>冻结 '+amount(r.held)+'</small></span><span>'+(r.uncertain?'待核':amount(r.cost))+
   '<small>'+supplierNames[r.supplier]+'</small></span><span>'+(r.status==='refunded'?'已撤回':r.issued?(r.viewed?'已查看':'已送达'):'未发放')+'<small>'+(r.receipt||'—')+'</small></span></button>').join('')||'<p class="empty">当前筛选条件下没有订单。</p>'
}
const total=(rows,k)=>rows.reduce((sum,r)=>sum+(r[k]||0),0)
function renderOpsNumbers(){
 const rows=report.rows
 const m=(title,value,sub)=>'<div><span>'+title+'</span><strong>'+value+'</strong><small>'+sub+'</small></div>'
 $('#figures').innerHTML=m('净收款 · USD',amount(total(rows,'net')),'冻结 '+amount(total(rows,'held'))+' · 已退 '+amount(total(rows,'returned')))+
   m('净采购成本',amount(total(rows,'cost')),'待核采购报价 '+amount(total(rows,'uncertain')))+
   m('已交付未退 / 全部订单',rows.filter(r=>r.issued&&!r.returned).length+' / '+rows.length,'履约处理中 '+rows.filter(r=>transient.has(r.status)).length+' 笔')+
   m('待处理',rows.filter(risk).length+' 笔','退款、收款失败或回执不符')
 $('#providers').innerHTML=report.routes.map(route=>{
   const items=rows.filter(r=>r.channel===route.id), n=items.filter(r=>r.issued).length
   const credit=route.id==='credits'
   return '<article class="panel provider"><div class="split"><div class="op-actions"><span class="icon">'+icon(credit?'M12 3 2 8l10 5 10-5-10-5ZM2 12l10 5 10-5M2 16l10 5 10-5':'M8 7l-5 5 5 5m8-10 5 5-5 5M14 4l-4 16')+'</span><h2>'+route.name+'</h2></div><div class="pill '+(route.enabled?'':'review')+'">'+(route.enabled?'模拟运行中':'已暂停')+'</div></div>'+
   '<p>'+(credit?'核对组织标识、美元额度与入账回执。':'核对个人账号、套餐档位和月度期限。')+'</p>'+
   '<div class="flowline">'+['核验通过','提交采购','完成交付','成功收款'].map((t,i)=>'<div><small>'+t+'</small><b>'+[items.filter(r=>r.subject).length,items.filter(r=>r.supplier!=='none').length,n,items.filter(r=>r.captured).length][i]+'</b></div>').join('')+'</div>'+
   '<div class="split">'+opsBtn('map','商品映射与采购价 →','link',route.id)+(report.scope==='all'?opsBtn('switch',route.enabled?'暂停接单':'启用接单','link',route.id):'<small>模拟渠道</small>')+'</div></article>'
 }).join('')
 $('#opsTime').textContent='更新于 '+new Date().toLocaleTimeString('zh-CN',{hour12:false})
 filterOps()
}
async function opsRender(quiet=false){
 const seq=++reportSeq
 const data=await request('ops')
 if(seq!==reportSeq||location.hash!=='#ops')return
 const unchanged=report?.scope===data.scope&&$('#opsRows')
 report=data
 setUnread(data.unread)
 if(quiet&&unchanged){renderOpsNumbers();return}
 const admin=data.scope==='all'
 const phases={all:'全部状态',risk:'待处理',open:'未完成',ok:'有净收款'}
 if(tracked.length)phases.batch='本轮联调'
 if(!phases[scopeFilter])scopeFilter='all'
 root.innerHTML=head('商家工作台',(admin?'全店流水 · 可管理渠道与售后':'当前浏览器的模拟订单 · 仅本机商家可查看全店')+' · 仅统计本版美元订单',
    '<div class="op-actions">'+opsBtn(admin?'lock':'unlock',admin?'退出全店':'查看全店','')+opsBtn('batch','双渠道联调','primary')+'</div>')+
    '<div id="figures"></div><div id="providers"></div><section class="panel opsbox"><div class="split"><h2>采购与交付 <small id="count"></small></h2><small id="opsTime"></small></div>'+
    '<div class="op-actions filters"><select aria-label="渠道" id="category">'+options({all:'全部渠道',credits:'API 服务商',plans:'订阅渠道'},typeFilter)+'</select><select aria-label="阶段" id="phase">'+options(phases,scopeFilter)+'</select>'+opsBtn('export','导出当前流水','link')+'</div>'+
    '<div class="oprow ophead"><span>商品 / 订单</span><span>对象 / 下单时间</span><span>订单进度</span><span>实收</span><span>成本</span><span>站内交付</span></div><div id="opsRows"></div></section>'+
    '<p class="tip">渠道展示历史次数，含后续退款的订单。筛选仅影响列表与导出。模拟成本按售价等额计算，待核订单不计入成本。真实支付、上游采购和官方订阅均未接入。</p>'
 renderOpsNumbers()
}
const caseLabels={approve:'撤回本单权益并全额模拟退款',deny:'驳回模拟退款，保留权益',void:'模拟确认上游撤单，解除冻结',waive:'商家承担成本，保留交付并停止收款'}
function casePanel(r){
 if(report.scope!=='all')return ''
 const actions={requested:['approve','deny'],review:['void'],collection:['waive']}
 return (actions[r.status]||[]).map(k=>opsBtn('case',caseLabels[k],'full',r.id+'/'+k)).join('')
}
function freeTestAccount(){
 const keys=Object.keys(shop.targets.plus)
 return ['person-b',...keys].find(id=>!shop.accounts[id]||product(shop.accounts[id].sku).legacy||shop.accounts[id].expires<=Date.now()/1000)||keys[0]
}
function batchPreview(){
 const tier=$('#batchPlan').value, totalCents=product('api').price*10+product(tier).price
 $('#batchPrice').textContent=amount(totalCents)
 $('#acceptBatch').checked=false
 $('#sendBatch').disabled=true
}
document.addEventListener('change',e=>{
 if(['batchPlan','batchOrg','batchPerson'].includes(e.target.id)){demoNonce=crypto.randomUUID();batchPreview()}
 if(e.target.id==='acceptBatch')$('#sendBatch').disabled=!e.target.checked
})
async function opsAction(b){
 const a=b.dataset.ops, id=b.dataset.id
 if(a==='show'||a==='receipt'){
  const d=shop.inbox.find(o=>o.oid===id)
  const o=await request('orders/'+id)
  if(d?.issued&&!d?.viewed)await request('orders/'+id+'/read',{})
  if(a==='show')present(o)
  else download('SIM-'+id+'.json',JSON.stringify({sandbox:true,notice:'本机测试记录，无官方效力',id,receipt:o.receipt,channel:o.route?.channel,product:product(o.sku).name,quantity:o.qty,unit:product(o.sku).unit,currency:o.currency,netPaidInCents:o.captured,refund:o.refund,orderInCents:o.cents,status:o.status,historicalGrant:o.grant},null,2),'application/json')
  await refresh();return
 }
 if(a==='unlock'){
  show(heading('查看全店模拟流水')+'<p>输入本机项目 private/merchant.key 文件内的管理口令。仅用于本机测试，授权一小时。请勿填写第三方密钥。</p><input type="password" class="admininput" id="opkey" autocomplete="off" placeholder="本机管理口令" aria-label="本机管理口令">'+opsBtn('auth','查看全店','primary full'));return
 }
 if(a==='auth'||a==='lock'){
   if(a==='auth'){const code=$('#opkey').value.trim();$('#opkey').value='';await request('ops/unlock',{code});detail.close()}
   else await request('ops/lock',{})
   scopeFilter='all';typeFilter='all';await opsRender();return
 }
 if(a==='switch'||a==='map'){
   const v=report.routes.find(p=>p.id===id)
   if(a==='map'){
    show(heading(v.name+' · 商品映射')+'<p>模拟采购价假设等于未税售价，不代表经销报价。</p>'+v.products.map(p=>'<div class="maprow"><span>'+product(p.sku).name+' · '+p.units+product(p.sku).unit+'<small>'+p.item+'</small></span><span>售价 '+amount(p.cents)+'<small>采购 '+amount(p.cost)+'</small></span></div>').join(''));return
   }
   await request('ops/routes/'+id,{enabled:!v.enabled})
   await refresh();message('已更新接单状态。已提交采购继续查原单。');return
 }
 if(a==='batch'){
   demoNonce=crypto.randomUUID()
   show(heading('双渠道自动联调')+'<p>以下为两笔独立模拟订单。确认后，测试程序会分别执行核验、预授权、采购、验收、入账和结算。不会对外付款。</p>'+
   '<div class="box"><label>API 预付 · $10<select id="batchOrg">'+options(shop.targets.api,'org-a')+'</select></label></div>'+
   '<div class="box"><label>个人订阅 · 1 个月<select id="batchPlan">'+options(planOptions(),'plus')+'</select></label><select aria-label="订阅账号" id="batchPerson">'+options(shop.targets.plus,freeTestAccount())+'</select></div>'+
   '<label class="agree"><input type="checkbox" id="acceptBatch"><span>已核对两个测试对象，同意模拟冻结 <b id="batchPrice"></b>，两单分别到账后再结算。订阅账号不合格时，两单都不会冻结。</span></label>'+
   '<button class="primary full" data-ops="launch" id="sendBatch" disabled>确认并启动两笔测试</button>')
   batchPreview();return
 }
 if(a==='launch'){
   const tier=$('#batchPlan').value
   const res=await request('ops/demo',{nonce:demoNonce,confirm:$('#acceptBatch').checked,total:product('api').price*10+product(tier).price,org:$('#batchOrg').value,person:$('#batchPerson').value,tier})
   tracked=res.orders;scopeFilter='batch';typeFilter='all';detail.close();await refresh();return
 }
 if(a==='case'){
   const [oid,action]=id.split('/')
   show(heading('确认处理原单')+'<p>'+oid+'</p><div class="box">'+caseLabels[action]+'。此操作仅影响本机模拟账本，完成后不可重复执行。</div>'+opsBtn('resolve','确认处理','primary full',id));return
 }
 if(a==='resolve'){
   await request('ops/cases/'+id,{})
   detail.close();await refresh();message('处理完成，原单与账本已同步。');return
 }
 if(a==='audit'){
   const r=report.rows.find(x=>x.id===id)
   show(heading('订单对账')+'<div class="box">'+pair('测试订单',r.id)+pair('买家标识',r.customer)+pair('渠道商品',r.item)+pair('接收对象',shop.targets[r.sku][r.subject]||'未核验')+pair('状态',shop.status[r.status])+pair('支付',fundNames[r.funds])+pair('净收款 / 冻结',amount(r.net)+' / '+amount(r.held))+pair('原价 / 已退',amount(r.cents)+' / '+amount(r.returned))+pair('采购报价',amount(r.quote))+pair('净采购成本',amount(r.cost))+pair('回执',r.receipt||'暂无已验证回执')+pair('交付时间',r.issued?date(r.issued)+' '+time(r.issued):'未发放')+'</div><p>'+r.latest+'</p><p>'+(risk(r)?(report.scope==='all'?'请核对原单，根据测试场景处理。':'需在「查看全店」中进入商家身份处理。'):'本机模拟数据，仅用于对账测试。')+'</p>'+casePanel(r)+ (shop.orders.some(x=>x.id===id)?'<button class="full" data-view="'+id+'">查看本单操作和完整进度</button>':''));return
 }
 if(a==='export'){
  const data=filterRows().map(r=>[r.id,r.customer,r.channel,r.item,r.subject,r.receipt,shop.status[r.status],r.cents,r.held,r.net,r.returned,r.cost,r.uncertain,r.issued?new Date(r.issued*1000).toISOString():''])
  download('relay-sandbox.csv','\ufeff订单号,买家标识,模拟渠道,模拟商品,测试对象,回执,状态,订单美分,冻结美分,净收款美分,已退款美分,净成本美分,待核报价美分,交付UTC\n'+data.map(r=>r.join(',')).join('\n'),'text/csv;charset=utf-8')
 }
}
setInterval(()=>{
 if(location.hash==='#ops'&&!detail.open&&!pending)opsRender(true).catch(()=>message('数据暂未更新，正在重试'))
},1350)
