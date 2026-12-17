const $ = s => document.querySelector(s)
const root = $('#main'), detail = $('#detail')
const modes = {normal:'正常交付',declined:'预授权被拒',signature:'回执签名错误',timeout:'超时后查单',reject:'拒单后解冻',mismatch:'回执对象不符',ineligible:'资格未通过',revoked:'采购前授权失效',capturefail:'已交付但收款失败'}
const transient = new Set(['held','settling','paid','buying','unknown','refunding'])
let shop, sku = 'api', qty = 10, target = 'org-a', mode = 'normal', current, poll, nonce, pending = false
let orderFilter='',refreshId=0
const amount = (cents,currency='USD') => (currency==='CNY'?'¥':'$') + (cents/100).toFixed(2)
const cash = (o,key='cents')=>amount(o[key],o.currency)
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
 if(!orders.length&&location.hash==='#orders'&&orderFilter)return '<div class="empty">没有符合筛选条件的订单。</div>'
 if(!orders.length)return '<div class="empty">还没有测试订单。<a href="#shop">去测试商城下单 →</a></div>'
 return '<div class="list">'+orders.map(o=>'<button class="row" data-view="'+o.id+'"><div><b>'+product(o.sku).name+' · '+o.qty+' '+product(o.sku).unit+'</b><small>'+date(o.created)+' '+time(o.created)+'</small></div><div class="targetname">'+dest(o)+'<small class="mono">'+o.id+'</small></div><strong>'+cash(o)+'</strong>'+badge(o)+'<span class="chev">›</span></button>').join('')+'</div>'
}
const planOptions=()=>Object.fromEntries(shop.products.filter(p=>!p.legacy&&p.id!=='api').map(p=>[p.id,p.name+' · $'+p.price/100]))
const usd=(cents)=>'$'+(cents/100).toFixed(2)
function priceGuide(){
 const ref=(url,label)=>'<a target="_blank" rel="noreferrer" href="'+url+'">'+label+' ↗</a>'
 const models=shop.pricing.models
 show(heading('计价说明 · 美元')+'<p>美国个人月费参考，'+shop.pricing.asof+' 核对。当地税费、汇率、优惠及套餐附带权益未模拟。</p>'+
  '<div class="rates">'+Object.values(planOptions()).map(v=>'<div>'+v+' / 月</div>').join('')+'</div>'+
  '<p class="sources">'+ref('https://openai.com/index/introducing-chatgpt-go/','Go')+ref('https://help.openai.com/en/articles/6950777-what-is-chatgpt-plus','Plus')+ref('https://help.openai.com/en/articles/9793128-about-chatgpt-pro-tiers','Pro 三档')+'</p>'+
  '<hr><h3>API 预付与用量估算</h3><p>最低 $5，默认 $10。其余面额为本店的模拟选项。美元余额随实际用量抵扣，不能换算为固定调用次数。</p>'+
  '<div class="box estimate"><label>短上下文 · 标准处理<select id="model">'+models.map((m,i)=>option(String(i),m[0],"1")).join('')+'</select></label><small id="rates"></small>'+
  '<div class="estimate-grid">'+['普通输入','缓存命中','输出'].map((t,i)=>'<label>'+t+' token<input id="tokens'+i+'" type="number" min="0" max="1000000000" value="'+[10000,0,2000][i]+'"></label>').join('')+'</div><strong id="estimated" role="status"></strong></div>'+
  '<p class="tip">三项数量互不重叠。未计缓存写入、工具与其他附加费。估算不会修改订单或测试余额。</p><p class="sources">'+
  ref('https://help.openai.com/en/articles/8264644-setting-up-and-managing-prepaid-api-billing','预付规则')+
  ref('https://developers.openai.com/api/docs/pricing?context-length=short&latest-pricing=standard','官方用量价目')+'</p>')
 estimate()
}
function estimate(){
 const m=shop.pricing.models[Number($('#model').value)]
 const ns=[0,1,2].map(i=>$('#tokens'+i).valueAsNumber)
 $('#rates').textContent='每百万 token 依次为 '+m.slice(1).map(x=>'$'+x.toFixed(2)).join(' / ')
 const total=ns.reduce((sum,n,i)=>sum+n*m[i+1],0)/1000000
 $('#estimated').textContent=ns.every(x=>Number.isInteger(x)&&x>=0&&x<=1000000000)?'预估用量费用  $'+total.toFixed(8).replace(/0{1,6}$/,''):'请输入 0 至 10 亿之间的整数'
}
detail.addEventListener('input',e=>{if(e.target.closest('.estimate'))estimate()})
function checkout(){
 const prod=product(sku), c=qty*prod.price, voucher=target==='voucher', credit=sku==='api'
 const group = ['api','plus'].map(k=>'<button class="group '+((k==='api')===credit?'selected':'')+'" data-sku="'+k+'" aria-pressed="'+((k==='api')===credit)+'"><span class="icon">'+icon(k==='api'?'M12 3 2 8l10 5 10-5-10-5ZM2 12l10 5 10-5M2 16l10 5 10-5':'M8 7l-5 5 5 5m8-10 5 5-5 5M14 4l-4 16')+'</span><span><b>'+(k==='api'?'API 预付':'ChatGPT 订阅')+'</b><small>'+(k==='api'?'组织美元余额':'个人月度套餐')+'</small></span><i class="mark"></i></button>').join('')
 const tiers=credit?prod.values.map(i=>'<button class="tier '+(qty===i?'selected':'')+'" data-qty="'+i+'" aria-pressed="'+(qty===i)+'"><b>$'+i+'</b><small>'+(i===10?'默认':i===5?'起充':'美元')+'</small></button>').join(''):
 shop.products.filter(p=>!p.legacy&&p.id!=='api').map(p=>'<button class="tier plan '+(p.id===sku?'selected':'')+'" data-sku="'+p.id+'" aria-pressed="'+(p.id===sku)+'"><b>'+p.name.slice(8)+'</b><small>$'+p.price/100+' / 月</small></button>').join('')
 const label = voucher?'确认码自动带入，只用于本浏览器核验收货对象，不含额度。':credit?'余额按组织累加，每笔模拟额度有效一年。无需提供 API Key。':'仅模拟一个月（按 UTC 计算），不自动续费。会拦截已有生效订阅的账号。'
 const active=!voucher&&!credit&&shop.accounts[target]?.sku!=='seat'&&shop.accounts[target]?.expires>Date.now()/1000
 root.innerHTML=head('自助充值','核验收货对象，核对金额。确认模拟到账后才扣款。','<label class="mode">测试场景<select id="mode">'+options(modes,mode)+'</select></label>')+
 '<div class="layout"><section class="panel"><div class="subhead"><span class="step">01</span><h2>选择服务</h2></div><div class="groups">'+group+
 '</div><hr><div class="subhead"><span class="step">02</span><h2>'+(credit?'选择预付金额':'选择个人套餐')+'</h2><button class="link pricelink" data-a="prices">价目与用量估算 ↗</button></div><div class="tiers">'+tiers+
 '</div><p class="tip">OpenAI 美国公开价参考 · 美元未含税 · '+shop.pricing.asof+'</p><hr><div class="subhead"><span class="step">03</span><h2>交付方式</h2></div><div class="tabs"><button data-way="direct" aria-pressed="'+!voucher+'">核验后直充</button><button data-way="voucher" aria-pressed="'+voucher+'">先领确认码</button></div>'+
 (voucher?'':'<label class="target"><span>'+(credit?'目标测试组织':'目标测试账号')+'</span><select id="target">'+options(shop.targets[sku],target)+'</select></label>')+
 '<p class="tip">'+(active?'该账号已有订阅，请更换测试账号，或在我的订单中查看原单。':label)+'</p></section><aside class="ticket"><div class="art">'+art()+'<span>RELAY &nbsp; / &nbsp; SANDBOX</span><h2>'+prod.name+'</h2><p>'+(credit?'API CREDITS &nbsp;·&nbsp; '+qty+' USD':'PERSONAL &nbsp;·&nbsp; 1 MONTH')+'</p></div><div class="details">'+
 pair('商品规格',qty+' '+prod.unit)+pair('交付对象',voucher?'领取后核验':shop.targets[sku][target])+pair('履约场景',modes[mode])+pair('结算方式','模拟预授权 · 单次扣款')+
 '</div><div class="cut"></div><div class="payzone"><div class="money">模拟总额 USD<strong>'+usd(c)+'</strong></div><button class="primary full" data-a="start" '+(!shop.available[sku]||active?'disabled':'')+'>'+(!shop.available[sku]?'该渠道暂停接单':active?'已有生效订阅':'下一步 · 核验对象')+' '+arrow+'</button><div class="sidenote">仅限本机演示 · 不扣款，不开通官方服务</div></div></aside></div>'+
 (shop.orders.length?'<section class="panel recent"><div class="split"><h2>最近订单</h2><a class="link" href="#orders">查看全部 →</a></div>'+rows(shop.orders.slice(0,3))+'</section>':'')
}
function setUnread(n){$('#unread').textContent=n>99?'99+':n?' '+n:''}
function render(){
 const view=['#orders','#accounts','#ops'].includes(location.hash)?location.hash:'#shop'
 document.querySelectorAll('nav a').forEach(a=>{if(a.hash===view)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')})
 const unread=shop.inbox.filter(d=>d.viewed===null&&d.issued).length
 setUnread(unread)
 if(view==='#ops'){return opsRender()}
 if(view==='#shop')return checkout()
 if(view==='#orders'){
   root.innerHTML=head('我的订单','本浏览器最近 100 笔测试订单。点击任意一笔查看支付和采购记录。','<button data-a="refresh">刷新订单</button>')+
   '<section class="panel"><div class="split"><h2>订单流水</h2><select aria-label="筛选订单状态" id="filter"><option value="">全部状态</option>'+options(shop.status,orderFilter)+'</select></div><div id="entries">'+rows(shop.orders.filter(o=>!orderFilter||o.status===orderFilter))+'</div></section>'
   return
 }
 inboxRender()
}
async function refresh(){
 const seq=++refreshId, data=await request('shop')
 if(seq!==refreshId)return
 shop=data
 if(shop.sandbox!==true)throw Error('未能确认沙箱状态')
 await render()
}
const supplierNames={void:'已撤销',reversed:'采购已退回',none:'未采购',pending:'采购结果待确认',confirmed:'支出已确认',declined:'拒单，未支出',uncertain:'支出未知，需核实'}
const fundNames={refunded:'已全额退款',none:'未授权',held:'已冻结',released:'已释放',captured:'已收款',failed:'收款失败'}
function safePanel(o){
 const s=o.status, prod=product(o.sku), credit=['api','credit'].includes(o.sku), ticket=o.target==='voucher'
 const names=shop.targets[o.sku], kind=credit?'API 组织':'个人账号'
 const plan=prod.name+' · '+o.qty+' '+prod.unit
 const title={binding:'核验接收对象',verified:'最后确认',held:'预授权成功',applied:'已模拟到账',released:'已解除冻结',collection:'已交付，收款异常',review:'暂停交付，等待复核',blocked:o.mode==='declined'?'预授权被拒':'预检未通过',expired:'确认已过期'}
 const details=pair('测试商品',plan)+pair(o.subject?'已核验的'+kind:'预期接收对象',o.subject?names[o.subject]:ticket?'本单确认后选择':names[o.target])+pair('测试总价',cash(o))
 const step=['binding','verified','held'].indexOf(s)
 const phase=step>=0?step:(s==='applied'?4:3)
 const steps='<div class="steps">'+['核验','确认','冻结','采购','结算'].map((item,i)=>'<span class="'+(phase===i?'active':phase>i?'done':'')+'">'+item+'</span>').join('')+'</div>'
 const balance='<div class="funds"><div>买家冻结<b>'+cash(o,'held')+'</b></div><div>买家实扣<b>'+cash(o,'captured')+'</b></div><div>商家采购<b>'+supplierNames[o.supplier]+'</b></div></div>'
 const summary='<div class="box">'+details+'</div>'
 const cancel='<button data-a="cancel">取消订单</button>'
 let body=heading(title[s]||shop.status[s])+(step>=0||['buying','unknown','settling','applied'].includes(s)?steps:'')+summary
 if(s==='binding'){
   if(ticket)body+='<div class="entry"><b>本单确认码 · 仅当前浏览器可用</b><code>'+o.entry+'</code><small>验证码已自动带入。它只用于本单核验，不含额度，不能在官方兑换。</small></div>'
   body+='<div class="authbox"><b>模拟服务商授权页</b><p>请模拟选择当前登录的'+kind+'。此处不登录真实账号，不粘贴任何凭据。</p><select aria-label="模拟授权对象" id="subject"><option value="">请选择当前登录的'+kind+'</option>'+options(names)+'</select></div><p>入口有效至 '+time(o.valid_until)+'。未核验不会冻结资金或采购。</p>'+balance+'<div class="actions">'+cancel+'<button class="primary" data-a="verify" id="verify" disabled>核验目标与资格</button></div>'
 }else if(s==='verified'){
   body+='<div class="authbox"><b>请核对收货对象</b><p>付款后不能更换对象。若选错，请取消本单后重新选择。</p><label class="agree"><input type="checkbox" id="agree"><span>我确认把 <b>'+plan+'</b> 充给 <b>'+names[o.subject]+'</b>，同意先冻结 '+cash(o)+'，核实到账后再扣款。</span></label></div><p>确认有效至 '+time(o.valid_until)+'。本次仅模拟，不会绑定银行卡。</p>'+balance+'<div class="actions">'+cancel+'<button class="primary" data-a="pay" id="authorize" disabled>模拟预授权 '+cash(o)+'</button></div>'
 }else{
   body+=balance+'<div class="split"><span>支付状态 · 模拟</span>'+fundNames[o.funds]+'</div>'
   if(s==='held')body+='<p>已冻结，尚未采购。约 <b id="seconds">'+Math.max(0,Math.ceil(o.next_at-Date.now()/1000))+'</b> 秒后自动提交模拟采购，进入采购后不能撤销。</p><button class="full" data-a="cancel">现在取消，解除冻结</button>'
   if(s==='review')body+='<p class="warn">回执无法确认。请先核对上游原单，不要重新购买。'+(o.held?'冻结最晚在 '+time(o.hold_until)+' 释放。':'冻结已释放。')+'</p>'
   if(s==='collection')body+='<p class="warn">商家已有模拟支出，买家实扣为零。请人工核账，切勿重复发货。</p>'
   if(o.grant)body+='<div class="box">'+(s==='refunded'?pair('已撤回原交付，退款号',o.refund)+pair('已退金额',cash(o)):(credit?pair('原单到账后余额',o.sku==='api'?usd(o.grant.balance*100):o.grant.balance+' 点'):'')+(o.grant.expires?pair('本笔权益到期',date(o.grant.expires)+' '+time(o.grant.expires)):'') )+'<small>仅本地模拟，未向第三方提交数据。</small></div>'
   if(s==='applied'&&o.currency==='USD'&&!o.service&&o.grant?.expires>Date.now()/1000)body+='<button class="link" data-a="ask">申请整单模拟退款</button>'
   if(s==='requested')body+='<p>商家审核中，原权益暂时保留。请在商家工作台以全店身份处理。</p>'
   if(['unknown','settling','buying'].includes(s))body+='<p>后台处理中。关闭窗口后可在「我的订单」继续查看。</p>'
   body+='<div class="trace">'+o.timeline.map(e=>'<section><time>'+time(e.timestamp)+'</time><b>'+shop.status[e.status]+'</b><small>'+e.note+'</small></section>').join('')+'</div>'
   if(o.grant)body+=receiptText(o)+'<button class="primary full" data-a="accounts">查看交付结果 →</button>'
   if(!transient.has(s)&&!o.grant)body+='<button class="full" data-a="close">关闭详情</button>'
 }
 body+='<div class="tip mono">'+o.id+(o.receipt?' · '+o.receipt:'')+'</div>'
 show(body)
 if(transient.has(s)||['binding','verified','requested','collection','review'].includes(s))watch(o)
}
function watch(o){
 clearTimeout(poll)
 poll=setTimeout(async()=>{
  if(!detail.open||current?.id!==o.id)return
  if(pending){watch(o);return}
  try{
   const next=await request('orders/'+o.id)
   if(!detail.open||current?.id!==o.id)return
   if(next.status===o.status&&next.funds===o.funds){
      const seconds=$('#seconds')
      if(seconds)seconds.textContent=Math.max(0,Math.ceil(o.next_at-Date.now()/1000))
      watch(o)
   }else{
      present(next)
      if(!transient.has(next.status))await refresh()
   }
  }catch(e){message('请从我的订单重新查询，切勿重复购买。')}
 },transient.has(o.status)?410:2200)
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
 let body=heading(open?'模拟收银台':'订单详情')+'<div class="money">'+badge(o)+'<strong>'+cash(o)+'</strong></div><div class="box">'+desc+(o.receipt?pair('模拟采购回执',o.receipt):'')+(o.refund?pair('退款编号',o.refund):'')+'</div>'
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
 if(b.dataset.ops)return opsAction(b)
 const action=b.dataset.a
 if(action==='prices'){priceGuide();return}
 if(action==='ask'){show(heading('申请模拟退款')+'<p>确认退回 '+cash(current)+'？仅限本机测试。商家审核通过后，同步撤回本单权益。每单可申请一次。</p><div class="actions"><button data-view="'+current.id+'">返回</button><button class="primary" data-a="refund">提交申请</button></div>');clearTimeout(poll);return}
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
   sku=b.dataset.sku;qty=sku==='api'?10:product(sku).values[0]
   if(target!=='voucher'&&!shop.targets[sku][target])target=Object.keys(shop.targets[sku])[0]
 }else if(b.dataset.qty)qty=Number(b.dataset.qty)
 else if(b.dataset.way)target=b.dataset.way==='voucher'?'voucher':target==='voucher'?Object.keys(shop.targets[sku])[0]:target
 else return
 nonce=null;checkout()
}
document.addEventListener('click',async ev=>{
 const b=ev.target.closest('button')
 if(!b||pending||b.disabled||b.id==='help')return
 pending=true;b.disabled=true
 try{await perform(b)}catch(e){message(e.message);if(detail.open&&current&&transient.has(current.status))watch(current)}finally{pending=false;b.disabled=false}
})
root.addEventListener('change',e=>{
 if(location.hash==='#ops'){filterOps();return}
 const id=e.target.id,v=e.target.value
 if(id==='filter'){orderFilter=v;$('#entries').innerHTML=rows(shop.orders.filter(o=>!v||o.status===v));return}
 if(id==='mode')mode=v
 if(id==='target')target=v
 nonce=null;checkout()
})
$('#help').onclick=()=>show(heading('买家操作指南')+'<div class="info"><b>01 · 选择要充到哪里</b>API 预付余额属于测试组织，订阅属于测试个人账号。确认码只打开本单核验步骤，没有使用价值。</div><div class="info"><b>02 · 验证并同意</b>在模拟授权页面选择已登录的对象。核对目标、数量和价格后，勾选确认。切勿提供密码、验证码、Session 或 API Key。</div><div class="info"><b>03 · 先冻结，到账再扣款</b>预授权后有约 6 秒可取消。系统复查后才采购。拒单解冻，回执不符暂停。请在交付中心核对结果。</div><p>本地沙箱，所有身份与支付行为均为模拟。在商家工作台可同时联调两条测试渠道。订单绑定当前浏览器 Cookie，有效期 7 天。未提供真实供应商或收款接口。</p>')
detail.onclose=()=>{clearTimeout(poll);current=null;refresh().catch(e=>message(e.message))}
window.addEventListener('hashchange',()=>{if(detail.open)detail.close();refresh().catch(e=>message(e.message));window.scrollTo(0,0)})
setInterval(()=>{if(!detail.open && !pending && location.hash!=='#ops' && shop?.orders.some(o=>transient.has(o.status)||['review','collection','binding','verified','requested'].includes(o.status)) && !['SELECT','INPUT'].includes(document.activeElement.tagName))refresh().catch(()=>{})},2300)
refresh().catch(()=>{root.textContent='本地服务未连接，请先运行 app.py，再打开本地测试地址。'})
