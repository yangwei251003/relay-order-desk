const $ = s => document.querySelector(s)
const root = $('#main'), detail = $('#detail')
const modes = {normal:'正常交付',timeout:'超时后查单',reject:'拒单后解冻',mismatch:'回执对象不符',ineligible:'资格未通过',revoked:'采购前授权失效',capturefail:'已交付但收款失败'}
const transient = new Set(['held','settling','paid','buying','unknown','refunding'])
let shop, sku = 'credit', qty = 10, target = 'org-a', mode = 'normal', current, poll, nonce, pending = false
const amount = cents => '¥' + (cents/100).toFixed(2)
const date = s => new Date(s*1000).toLocaleDateString('zh-CN')
const time = s => new Date(s*1000).toLocaleTimeString('zh-CN',{hour12:false})
const product = key => shop.products.find(p=>p.id===key)
const option = (id,text,v) => '<option value="'+id+'" '+(id===v?'selected':'')+'>'+text+'</option>'
const options = (obj,v) => Object.entries(obj).map(([k,label])=>option(k,label,v)).join('')
const dest = r => shop.targets[r.sku][r.grant?.target||r.subject||r.target] || '凭证确认'
const pair = (k,v) => '<div class="split"><span>'+k+'</span><b>'+v+'</b></div>'
const badge = r => '<div class="pill '+r.status+'">'+shop.status[r.status]+'</div>'
const icon = path => '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+path+'"/></svg>'
const arrow = icon('M4 12h16m-6-6 6 6-6 6')
const clip = icon('M5 4h10v3M5 4v12h3m1-8h11v13H9z')
const head=(title,note,extra='')=>'<div class="heading"><div><h1>'+title+'</h1><p>'+note+'</p></div>'+extra+'</div>'
function art(){
 let lines=''
 for(let i=0;i<56;i++){
    const x=149+i*2, y=184-i*1.3
    lines+='<path d="M'+x+' '+(y+40)+' C'+(210+i*2)+' '+(111-i*1.9)+' '+(245+i*2)+' '+(234-i*4.4)+' '+(273+i*2)+' '+(72-i*2.1)+' S'+(403+i)+' '+(93+i*2)+' 466 '+(53+i*2)+'"/>'
 }
 return '<svg viewBox="0 0 400 176" preserveAspectRatio="none" fill="none" aria-hidden="true"><g stroke="#c6ebad" stroke-width=".85">'+lines+'</g><circle cx="341" cy="51" r="17" fill="#ff7852"/><path d="M0 153H145" stroke="#87ae94" opacity=".4" stroke-dasharray="3 4"/></svg>'
}
async function request(path,body){
 const r=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Relay-Lab':'1'},body:JSON.stringify(body)})
 const d=await r.json()
 if(!r.ok)throw Error(d.error||'请求未完成')
 return d
}
function message(text){
 if(detail.open){let el=$('#notice'); if(el){el.textContent=text;el.scrollIntoView({block:'nearest'})}return}
 const el=$('#toast'); el.textContent=text; el.style.display='block'
 clearTimeout(message.timer); message.timer=setTimeout(()=>el.style.display='none',3100)
}
function heading(text){return '<div class="split"><h2 id="dialogtitle">'+text+'</h2><button class="close" data-a="close" aria-label="关闭">×</button></div>'}
function show(html){
 detail.innerHTML=html+'<div role="status" id="notice" class="tip"></div>'
 if(!detail.open)detail.showModal()
 detail.scrollTop=0
}
function rows(orders){
 if(!orders.length)return '<div class="empty">还没有测试订单。<a href="#shop">去测试商城下单 →</a></div>'
 return '<div class="list">'+orders.map(o=>'<button class="row" data-view="'+o.id+'"><div><b>'+product(o.sku).name+' · '+o.qty+' '+product(o.sku).unit+'</b><small>'+date(o.created)+' '+time(o.created)+'</small></div><div class="targetname">'+dest(o)+'<small class="mono">'+o.id+'</small></div><strong>'+amount(o.cents)+'</strong>'+badge(o)+'<span class="chev">›</span></button>').join('')+'</div>'
}
function checkout(){
 const prod=product(sku), c=qty*prod.price, voucher=target==='voucher', credit=sku==='credit'
 const group = shop.products.map(p=>'<button class="group '+(p.id===sku?'selected':'')+'" data-sku="'+p.id+'" aria-pressed="'+(p.id===sku)+'"><span class="icon">'+icon(p.id==='credit'?'M12 3 2 8l10 5 10-5-10-5ZM2 12l10 5 10-5M2 16l10 5 10-5':'M8 7l-5 5 5 5m8-10 5 5-5 5M14 4l-4 16')+'</span><span><b>'+p.name+'</b><small>'+(p.id==='credit'?'增加组织测试点数':'延长个人测试期限')+'</small></span><i class="mark"></i></button>').reverse().join('')
 const tiers=prod.values.map(i=>'<button class="tier '+(qty===i?'selected':'')+'" data-qty="'+i+'" aria-pressed="'+(qty===i)+'"><b>'+i+'<span>'+prod.unit+'</span></b><small>'+amount(i*prod.price)+'</small></button>').join('')
 const label = voucher?'先领取确认码，再选择测试账号并核验。不付款也能取消，确认码本身不含额度。':credit?'模拟直充到所选 API 组织，测试点数会累加。':'模拟订阅绑定到所选个人账号，已有期限会顺延。'
 root.innerHTML=head('自助充值','先核验目标，再预授权。模拟到账后才扣款，无需提供账号密码或 Session。','<label class="mode">测试场景<select id="mode">'+options(modes,mode)+'</select></label>')+
 '<div class="layout"><section class="panel"><div class="subhead"><span class="step">01</span><h2>选择服务</h2></div><div class="groups">'+group+
 '</div><hr><div class="subhead"><span class="step">02</span><h2>'+(credit?'选择额度':'选择时长')+'</h2></div><div class="tiers">'+tiers+
 '</div><hr><div class="subhead"><span class="step">03</span><h2>交付方式</h2></div><div class="tabs"><button data-way="direct" aria-pressed="'+!voucher+'">核验后直充</button><button data-way="voucher" aria-pressed="'+voucher+'">先领确认码</button></div>'+
 (voucher?'':'<label class="target"><span>'+(credit?'目标测试组织':'目标测试账号')+'</span><select id="target">'+options(shop.targets[sku],target)+'</select></label>')+
 '<p class="tip">'+label+'</p></section><aside class="ticket"><div class="art">'+art()+'<span>RELAY &nbsp; / &nbsp; SANDBOX</span><h2>'+prod.name+'</h2><p>'+(credit?'API CREDITS':'SUBSCRIPTION')+' &nbsp;·&nbsp; '+qty+(credit?' PTS':' DAYS')+'</p></div><div class="details">'+
 pair('商品规格',qty+' '+prod.unit)+pair('交付对象',voucher?'领取后核验':shop.targets[sku][target])+pair('履约场景',modes[mode])+
 '</div><div class="cut"></div><div class="payzone"><div class="money">测试订单金额<strong>'+amount(c)+'</strong></div><button class="primary full" data-a="start">下一步 · 核验对象 '+arrow+'</button><div class="sidenote">测试价格 · 不会扣款或开通官方服务</div></div></aside></div>'+
 (shop.orders.length?'<section class="panel recent"><div class="split"><h2>最近订单</h2><a class="link" href="#orders">查看全部 →</a></div>'+rows(shop.orders.slice(0,3))+'</section>':'')
}
function render(){
 const view=['#orders','#accounts'].includes(location.hash)?location.hash:'#shop'
 document.querySelectorAll('nav a').forEach(a=>{if(a.hash===view)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')})
 if(view==='#shop')return checkout()
 if(view==='#orders'){
   root.innerHTML=head('我的订单','本浏览器最近 100 笔测试订单。点击任意一笔查看支付和采购记录。','<button data-a="refresh">刷新订单</button>')+
   '<section class="panel"><div class="split"><h2>订单流水</h2><select aria-label="筛选订单状态" id="filter"><option value="">全部状态</option>'+options(shop.status,'')+'</select></div><div id="entries">'+rows(shop.orders)+'</div></section>'
   return
 }
 let items=''
 for(const [kind,targets] of Object.entries(shop.targets))for(const [id,name] of Object.entries(targets)){
    const g=shop.accounts[id]
    const balance=kind==='credit'?(g?.balance||0)+' 点':(g?.expires?date(g.expires)+' 到期':'未开通')
    items+='<section class="panel"><div class="split"><span class="eyebrow">'+(kind==='credit'?'API ORGANIZATION':'PERSONAL ACCOUNT')+'</span><div class="pill">模拟</div></div><h2>'+name+'</h2><strong>'+balance+'</strong><hr><div class="split"><span>'+product(kind).name+'</span>'+(g?'<button class="link" data-view="'+g.oid+'">最近入账 →</button>':'<a class="link" href="#shop">前往商城</a>')+'</div></section>'
 }
 root.innerHTML=head('测试账户','仅展示本浏览器的本地测试记录，和 OpenAI 官方账号没有关联。','<button data-a="refresh">刷新权益</button>')+'<div class="accounts">'+items+'</div>'
}
async function refresh(){
 shop=await request('shop')
 if(shop.sandbox!==true)throw Error('未能确认沙箱状态')
 render()
}
const supplierNames={none:'未采购',pending:'采购结果待确认',confirmed:'支出已确认',declined:'拒单，未支出',uncertain:'支出未知，需核实'}
const fundNames={none:'未授权',held:'已冻结',released:'已释放',captured:'已收款',failed:'收款失败'}
function safePanel(o){
 const s=o.status, prod=product(o.sku), credit=o.sku==='credit', ticket=o.target==='voucher'
 const names=shop.targets[o.sku], kind=credit?'API 组织':'个人账号'
 const plan=prod.name+' · '+o.qty+' '+prod.unit
 const title={binding:'核验接收对象',verified:'最后确认',held:'预授权成功',applied:'已模拟到账',released:'已解除冻结',collection:'已交付，收款异常',review:'暂停交付，等待复核',blocked:'资格未通过',expired:'确认已过期'}
 const details=pair('测试商品',plan)+pair(o.subject?'已核验的'+kind:'预期接收对象',o.subject?names[o.subject]:ticket?'本单确认后选择':names[o.target])+pair('测试总价',amount(o.cents))
 const step=['binding','verified','held'].indexOf(s)
 const phase=step>=0?step:(s==='applied'?4:3)
 const steps='<div class="steps">'+['核验','确认','冻结','采购','结算'].map((item,i)=>'<span class="'+(phase===i?'active':phase>i?'done':'')+'">'+item+'</span>').join('')+'</div>'
 const balance='<div class="funds"><div>买家冻结<b>'+amount(o.held)+'</b></div><div>买家实扣<b>'+amount(o.captured)+'</b></div><div>商家采购<b>'+supplierNames[o.supplier]+'</b></div></div>'
 const summary='<div class="box">'+details+'</div>'
 const cancel='<button data-a="cancel">取消订单</button>'
 let body=heading(title[s]||shop.status[s])+(step>=0||['buying','unknown','settling','applied'].includes(s)?steps:'')+summary
 if(s==='binding'){
   if(ticket)body+='<div class="entry"><b>本单确认码 · 仅当前浏览器可用</b><code>'+o.entry+'</code><small>验证码已自动带入。它只用于本单核验，不含额度，不能在官方兑换。</small></div>'
   body+='<div class="authbox"><b>模拟服务商授权页</b><p>请模拟选择当前登录的'+kind+'。此处不登录真实账号，不粘贴任何凭据。</p><select aria-label="模拟授权对象" id="subject"><option value="">请选择当前登录的'+kind+'</option>'+options(names)+'</select></div><p>入口有效至 '+time(o.valid_until)+'。未核验不会冻结资金或采购。</p>'+balance+'<div class="actions">'+cancel+'<button class="primary" data-a="verify" id="verify" disabled>核验目标与资格</button></div>'
 }else if(s==='verified'){
   body+='<div class="authbox"><b>请核对收货对象</b><p>付款后不能更换对象。若选错，请取消本单后重新选择。</p><label class="agree"><input type="checkbox" id="agree"><span>我确认把 <b>'+plan+'</b> 充给 <b>'+names[o.subject]+'</b>，同意先冻结 '+amount(o.cents)+'，核实到账后再扣款。</span></label></div><p>确认有效至 '+time(o.valid_until)+'。本次仅模拟，不会绑定银行卡。</p>'+balance+'<div class="actions">'+cancel+'<button class="primary" data-a="pay" id="authorize" disabled>模拟预授权 '+amount(o.cents)+'</button></div>'
 }else{
   body+=balance+'<div class="split"><span>支付状态 · 模拟</span>'+fundNames[o.funds]+'</div>'
   if(s==='held')body+='<p>已冻结，尚未采购。约 <b id="seconds">'+Math.max(0,Math.ceil(o.next_at-Date.now()/1000))+'</b> 秒后自动提交模拟采购，进入采购后不能撤销。</p><button class="full" data-a="cancel">现在取消，解除冻结</button>'
   if(s==='review')body+='<p class="warn">回执无法确认。请先核对上游原单，不要重新购买。'+(o.held?'冻结最晚在 '+time(o.hold_until)+' 释放。':'冻结已释放。')+'</p>'
   if(s==='collection')body+='<p class="warn">商家已有模拟支出，买家实扣为零。请人工核账，切勿重复发货。</p>'
   if(o.grant)body+='<div class="box">'+pair(credit?'本次入账后测试点数':'本次模拟有效期至',credit?o.grant.balance+' 点':date(o.grant.expires)+' '+time(o.grant.expires))+'<small>仅本地模拟，未向第三方提交数据。</small></div>'
   if(['unknown','settling','buying'].includes(s))body+='<p>后台处理中。关闭窗口后可在「我的订单」继续查看。</p>'
   body+='<div class="trace">'+o.timeline.map(e=>'<section><time>'+time(e.timestamp)+'</time><b>'+shop.status[e.status]+'</b><small>'+e.note+'</small></section>').join('')+'</div>'
   if(o.grant)body+='<button class="primary full" data-a="accounts">查看测试账户 →</button>'
   if(!transient.has(s)&&!o.grant)body+='<button class="full" data-a="close">关闭详情</button>'
 }
 body+='<div class="tip mono">'+o.id+(o.receipt?' · '+o.receipt:'')+'</div>'
 show(body)
 if(transient.has(s))watch(o)
}
function watch(o){
 clearTimeout(poll)
 poll=setTimeout(async()=>{
  if(!detail.open||current?.id!==o.id)return
  if(pending){watch(o);return}
  try{
   const next=await request('orders/'+o.id)
   if(!detail.open||current?.id!==o.id)return
   if(next.status===o.status){
      const seconds=$('#seconds')
      if(seconds)seconds.textContent=Math.max(0,Math.ceil(o.next_at-Date.now()/1000))
      watch(o)
   }else{
      present(next)
      if(!transient.has(next.status))await refresh()
   }
  }catch(e){message('请从我的订单重新查询，切勿重复购买。')}
 },410)
}
detail.addEventListener('change',e=>{
 if(e.target.id==='subject')$('#verify').disabled=!e.target.value
 if(e.target.id==='agree')$('#authorize').disabled=!e.target.checked
})
function present(o){
 clearTimeout(poll)
 current=o
 if(o.version===2){safePanel(o);return}
 const prod=product(o.sku), open=o.status==='pending', ready=o.status==='ready'
 const desc=pair('测试商品',prod.name+' · '+o.qty+' '+prod.unit)+pair('交付对象',dest(o))+pair('订单号',o.id)
 let body=heading(open?'模拟收银台':'订单详情')+'<div class="money">'+badge(o)+'<strong>'+amount(o.cents)+'</strong></div><div class="box">'+desc+(o.receipt?pair('模拟采购回执',o.receipt):'')+(o.refund?pair('退款编号',o.refund):'')+'</div>'
 if(open){
   body+='<p>旧版未支付订单不能继续扣款，请取消后重新下单。</p><button data-a="cancel">取消旧订单</button>'
 }else{
   if(ready)body+='<h3>一次性测试凭证</h3><code>'+o.code+'</code><div class="box"><label>选择领取账号<select id="receiver">'+options(shop.targets[o.sku])+'</select></label><div class="actions"><button data-a="copy">复制凭证</button><button class="primary" data-a="claim">确认领取</button></div></div>'
   if(o.grant)body+='<div class="box">'+pair(o.sku==='credit'?'入账后测试点数':'本次续期至',o.grant.expires?date(o.grant.expires):o.grant.balance+' 点')+'<small>本地模拟结果，不是官方到账凭证。</small></div>'
   body+='<div class="trace">'+o.timeline.map(e=>'<section><time>'+time(e.timestamp)+'</time><b>'+shop.status[e.status]+'</b><small>'+e.note+'</small></section>').join('')+'</div>'
   if(o.status==='review')body+='<p>请先核对目标账号和原始采购回执。系统不会自动重复采购或错误发放。</p>'
   if(o.payment && !transient.has(o.status))body+='<div class="split"><small>历史订单</small>'+(ready?'<button class="link" data-a="cancel">退回测试款</button>':o.grant?'<button data-a="accounts" class="link">查看测试账户 →</button>':'')+'</div>'
   if(transient.has(o.status))body+='<p>后台正在处理，关闭后可在「我的订单」继续查看。</p>'
 }
 show(body)
 if(transient.has(o.status))poll=setTimeout(async()=>{
    try{
      const next=await request('orders/'+o.id)
      if(!detail.open||current?.id!==o.id)return
      present(next)
      if(!transient.has(next.status))await refresh()
    }catch(e){message('暂时无法查单，请稍后从我的订单重新查看。')}
 },450)
}
async function perform(b){
 const action=b.dataset.a
 if(action==='close'){detail.close();return}
 if(action==='refresh'){await refresh();return}
 if(action==='accounts'){detail.close();location.hash='accounts';return}
 if(action==='copy'){await navigator.clipboard.writeText(current.code);message('已复制，仅在此测试订单中有效。');return}
 if(action==='start'){
    nonce??=crypto.randomUUID()
    const o=await request('orders',{nonce,sku,qty,target,mode})
    nonce=null;present(o);await refresh();return
 }
 if(b.dataset.view){present(await request('orders/'+b.dataset.view));return}
 if(action&&current){
    let body={}
    if(action==='verify')body={entry:current.entry||'',subject:$('#subject').value}
    if(action==='pay')body={proof:current.proof,subject:current.subject,cents:current.cents,accepted:$('#agree').checked}
    if(action==='claim')body={code:current.code,target:$('#receiver').value}
    const o=await request('orders/'+current.id+'/'+action,body)
    if(detail.open)present(o)
    if(o.notification==='duplicate')message('重复通知已忽略，未重复采购或发货。')
    await refresh()
    return
 }
 if(b.dataset.sku){
   sku=b.dataset.sku;qty=product(sku).values[0]
   if(target!=='voucher')target=Object.keys(shop.targets[sku])[0]
 }else if(b.dataset.qty)qty=Number(b.dataset.qty)
 else if(b.dataset.way)target=b.dataset.way==='voucher'?'voucher':Object.keys(shop.targets[sku])[0]
 else return
 nonce=null;checkout()
}
document.addEventListener('click',async ev=>{
 const b=ev.target.closest('button')
 if(!b||pending||b.id==='help')return
 pending=true;b.disabled=true
 try{await perform(b)}catch(e){message(e.message);if(detail.open&&current&&transient.has(current.status))watch(current)}finally{pending=false;b.disabled=false}
})
root.addEventListener('change',e=>{
 const id=e.target.id,v=e.target.value
 if(id==='filter'){$('#entries').innerHTML=rows(shop.orders.filter(o=>!v||o.status===v));return}
 if(id==='mode')mode=v
 if(id==='target')target=v
 nonce=null;checkout()
})
$('#help').onclick=()=>show(heading('买家操作指南')+'<div class="info"><b>01 · 选择要充到哪里</b>API 点数属于测试组织，订阅属于测试个人账号。确认码只打开本单核验步骤，没有使用价值。</div><div class="info"><b>02 · 验证并同意</b>在模拟授权页面选择已登录的对象。核对目标、数量和价格后，勾选确认。切勿提供密码、验证码、Session 或 API Key。</div><div class="info"><b>03 · 先冻结，到账再扣款</b>预授权后有约 6 秒可取消。系统复查后才采购。拒单解冻，回执不符暂停。请在测试账户核对结果。</div><p>本地沙箱，所有身份与支付行为均为模拟。订单绑定当前浏览器 Cookie，有效期 7 天。未提供真实供应商或收款接口。</p>')
detail.onclose=()=>{clearTimeout(poll);current=null;refresh().catch(e=>message(e.message))}
window.addEventListener('hashchange',()=>{refresh().catch(e=>message(e.message));window.scrollTo(0,0)})
setInterval(()=>{if(!detail.open && !pending && shop?.orders.some(o=>transient.has(o.status)) && !$('#filter')?.value)refresh().catch(()=>{})},2300)
refresh().catch(()=>{root.textContent='本地服务未连接，请先运行 app.py，再打开本地测试地址。'})
