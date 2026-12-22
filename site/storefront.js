'use strict'
const $ = s=>document.querySelector(s)
const all=s=>[...document.querySelectorAll(s)]
const txt=(s,t)=>{$(s).textContent=t}
const money=n=>n==null?'待定价':'¥'+(n/100).toFixed(2)
const channels={wechat:'微信支付',alipay:'支付宝'}
const codeRE=/^PLUS-(?:[A-Z2-7]{4}-){5}[A-Z2-7]{4}$/
const empty={prices:{},methods:[],open:false}
const staticPage=location.hostname.endsWith('.github.io')||location.protocol==='file:'
const mobile=()=>/Mobile|Android|iPhone/i.test(navigator.userAgent)
let catalog=empty, binding=null, order=null, busy=false, serial=0, refreshing=false, disconnected=false, dismissed=''
const planMarks={go:'outline',plus:'sky',pro100:'duo',pro200:'solid',pro500:'onyx'}
const pick=()=>$('input[name=pay]:checked')?.value
async function request(path,data){
 const res=await fetch('/api/'+path,data?{method:'POST',headers:{'Content-Type':'application/json','X-Relay':'1'},body:JSON.stringify(data),cache:'no-store'}:{cache:'no-store'})
 let obj
 try{obj=await res.json()}catch{throw Error('服务暂时无法连接，请稍后刷新。')}
 if(!res.ok)throw Error(obj.error||'请求未完成，请稍后刷新。')
 return obj
}
function errorText(error){return error instanceof TypeError?'连接中断，请刷新并核对原单。':error.message}
function notice(msg,err=false){txt('#verifyNote',msg);$('#verifyNote').classList.toggle('error',err)}
function plans(){
 $('#plans').innerHTML=['Go','Plus','Pro 100','Pro 200','Pro 500'].map((name,i)=>{
  const key=['go','plus','pro100','pro200','pro500'][i]
  const selected=key==='plus', price=catalog.prices[key]
  return '<button type="button" class="plan '+(selected?'chosen':'')+'" '+(selected?'aria-haspopup="dialog" aria-label="Plus，已选中，'+(price==null?'按月订阅':money(price)+' 每月')+'，查看套餐说明"':'disabled')+'>'+
   '<img class="planMark" width="30" height="30" src="./site/'+planMarks[key]+'.webp" alt="">'+
   (selected?'<svg class="checkmark"><use href="#tick"/></svg>':'')+'<b>'+name+'</b>'+
   (price!=null?'<small>'+money(price)+'</small>':'')+
   (!selected?'<small>暂不支持</small>':price==null?'<small>按月订阅</small>':'')+'</button>'
 }).join('')
}
function reset(){
 serial++;binding=null;$('#confirmed').checked=false;$('#code').value=''
 notice('仅使用授权页提供的一次性授权码，请勿提交密码或登录凭据。')
 txt('#hint','')
}
function sync(){
 if(order)return
 $('#recipient').hidden=!binding
 $('.authorize').hidden=!!binding
 txt('#account',binding?.email||'待核验')
 txt('#amount',money(catalog.prices.plus))
 const open=catalog.open&&!disconnected
 $('#code').disabled=!open||busy;$('#change').disabled=busy
 $('#verify').disabled=!open||busy||!codeRE.test($('#code').value)
 all('[name=pay]').forEach(x=>{
  x.disabled=!open||busy||!catalog.methods.includes(x.value)
  if(!catalog.methods.includes(x.value))x.checked=false
 })
 $('#confirmed').disabled=busy
 const canPay=open&&binding&&$('#confirmed').checked&&pick()&&!busy
 $('#submit').disabled=!canPay
 txt('#submit',busy?'正在处理…':!open?'暂未开放购买':!binding?'请先核验账号':!$('#confirmed').checked?'请确认接收邮箱':!pick()?'请选择支付方式':'确认支付 '+money(binding.fen))
 txt('#availability',disconnected?'连接中断，请刷新页面':!open?'恢复开放前不会收取费用':'单次付款，不会自动续费')
 if(!open)notice('当前暂未开放授权和付款，请稍后再来。')
}
function install(data){
 const invalidate=catalog.revision!=null&&(catalog.revision!==data.revision||catalog.open!==data.open)
 const opening=!catalog.open&&data.open
 catalog=data
 if(opening&&!order)reset()
 if(invalidate&&!order){
  const former=!!binding
  reset()
  if(former)notice('商品信息有更新，请重新核验后再确认价格。',true)
 }
 plans();sync()
}
async function exchange(){
 if(busy||!catalog.open||disconnected||order)return
 const code=$('#code').value
 if(!codeRE.test(code)){notice('请输入授权页提供的一次性授权码。',true);return}
 const n=++serial
 busy=true;sync();notice('正在核验接收账号…')
 try{
  const result=await request('reserve',{code,revision:catalog.revision})
  if(n!==serial)return
  if(result.fen!==catalog.prices.plus)throw Error('价格已发生变化，请重新核验。')
  binding=result;txt('#email',result.email);$('#confirmed').checked=false
 }catch(e){notice(errorText(e),true)}
 finally{$('#code').value='';busy=false;sync();if(binding)$('#confirmed').focus()}
}
$('#code').addEventListener('paste',e=>{
 e.preventDefault()
 const value=e.clipboardData.getData('text/plain').trim().toUpperCase()
 if(!codeRE.test(value)){$('#code').value='';sync();notice('仅可粘贴 PLUS 开头的一次性授权码。其他内容已丢弃。',true);return}
 $('#code').value=value;exchange()
})
$('#code').oninput=e=>{
 const value=e.target.value.toUpperCase()
 if(!/^[A-Z2-7-]{0,34}$/.test(value)||value.length>=5&&!value.startsWith('PLUS-')){
  e.target.value='';notice('授权码格式有误，请勿提交登录凭据。',true)
 }else{e.target.value=value;notice('请完整输入 PLUS 开头的一次性授权码。')}
 sync()
 if(codeRE.test(e.target.value))exchange()
}
$('#verify').onclick=exchange
$('#confirmed').onchange=sync
$('#change').onclick=()=>{reset();sync();$('#code').focus()}
all('[name=pay]').forEach(x=>x.onchange=()=>{txt('#hint',x.value==='wechat'?'付款时请用微信扫描支付二维码。':'请在支付宝收银台核对支付金额。');sync()})
function add(node,tag,content,cls=''){
 const el=document.createElement(tag);el.textContent=content;el.className=cls;node.append(el);return el
}
function alipay(fields){
 const form=document.createElement('form')
 form.action='https://openapi.alipay.com/gateway.do?charset=utf-8';form.method='post';form.acceptCharset='UTF-8'
 for(const [name,value] of Object.entries(fields)){
  const input=document.createElement('input');input.type='hidden';input.name=name;input.value=value;form.append(input)
 }
 document.body.append(form);form.submit();form.remove()
}
function renderOrder(r){
 const current=order
 if(r&&!order)reset()
 order=r
 $('#buy').hidden=!!r;$('#progress').hidden=!r
 all('.journey li').forEach((el,i)=>{
  if(i===(!r?0:r.paid?2:1))el.setAttribute('aria-current','step')
  else el.removeAttribute('aria-current')
 })
 if(!r){reset();txt('.total span','应付金额');sync();return}
 if(current&&current.oid===r.oid&&current.status===r.status&&current.url===r.url&&current.qr===r.qr&&Boolean(current.form)===Boolean(r.form))return
 const el=$('#progress');el.replaceChildren()
 txt('#account',r.masked);txt('#amount',money(r.fen));txt('.total span',r.paid?'已付金额':'订单金额')
 txt('#submit',r.label);$('#submit').disabled=true
 txt('#availability',channels[r.channel]+' · '+(r.paid?'付款已确认':'请勿重复支付'))
 if(r.status==='active'){
  const reward=add(el,'img','','activeMark')
  reward.src='./site/sun.webp';reward.alt=''
 }
 add(el,'h2',r.label)
 add(el,'p','订单号 '+r.oid)
 if(r.status==='waiting'&&(r.qr||r.form)){
  add(el,'p','请在 '+new Date(r.deadline*1000).toLocaleTimeString('zh-CN',{hour12:false})+' 前完成付款。')
  if(r.qr){const img=add(el,'img','');img.alt='微信支付二维码';img.src='data:image/png;base64,'+r.qr
   add(el,'p','请用微信扫一扫，核对金额后付款。')}
  if(r.form)add(el,'button','前往支付宝收银台','primary').onclick=()=>alipay(r.form)
 }else if(r.status==='ready'){
  add(el,'p','请用已确认的账号领取 Plus，无需再次支付。领取后返回本页查看结果。')
  const link=add(el,'a','领取 Plus 订阅 ↗','primary');link.href=r.url;link.target='_blank';link.rel='noopener noreferrer'
 }else if(r.status==='active')add(el,'p','Plus 已生效，有效期至 '+new Date(r.expires*1000).toLocaleDateString('zh-CN')+'。')
 else if(r.status==='review')add(el,'p','请保留订单号并联系商家，核对完成前请勿再次付款。 '+(catalog.contact||''))
 else if(r.status==='expired')add(el,'p','请勿再向原付款单转账。')
 else add(el,'p','正在查询原订单，请勿重新付款。页面将自动更新。')
 if(['active','expired'].includes(r.status)){
  add(el,'button','返回商城','textlink blue').onclick=()=>{dismissed=r.oid;txt('.total span','应付金额');renderOrder(null)}
 }else add(el,'button','刷新进度','textlink blue').onclick=refresh
 add(el,'p','','error').id='pollNote'
}
$('#submit').onclick=async()=>{
 if(busy||!binding||!$('#confirmed').checked||!pick()||!catalog.open)return
 const data={ref:binding.ref,fen:binding.fen,method:pick(),confirmed:true,revision:catalog.revision,mobile:mobile()}
 busy=true;sync()
 try{
  const r=await request('checkout',data)
  renderOrder(r);$('#progress').scrollIntoView({block:'nearest'})
  if(r.form)alipay(r.form)
 }catch(e){txt('#hint',errorText(e));$('#hint').className='error'}
 finally{busy=false;sync();if(!order)refresh()}
}
async function refresh(){
 if(staticPage||busy||refreshing)return
 refreshing=true
 try{
  const data=await request('catalog')
  const recovery=disconnected
  disconnected=false
  if(busy)return
  if(recovery||catalog.revision!==data.revision||data.open!==catalog.open||catalog.methods.join()!==data.methods.join())install(data)
  if(recovery&&data.open&&!binding)notice('请重新核对账号后付款。')
  const {order:r}=await request('current')
  if(busy)return
  if(r&&r.oid!==dismissed)renderOrder(r)
  if(!r&&order)renderOrder(null)
  if($('#pollNote'))txt('#pollNote','')
 }catch{
  disconnected=true
  if($('#pollNote'))txt('#pollNote','暂时无法查单，请保留订单号，稍后刷新。')
  sync()
 }finally{refreshing=false}
}
function dialog(title,rows,mark=''){
 const image=$('#dialogMark')
 image.hidden=!mark
 if(mark)image.src='./site/'+mark+'.webp'
 else image.removeAttribute('src')
 const el=$('#content');el.replaceChildren();txt('#dialogTitle',title)
 for(const [h,t] of rows){add(el,'h3',h);add(el,'p',t)}
 $('#details').showModal()
 return el
}
$('#close').onclick=()=>$('#details').close()
function showPlus(){
 const body=dialog('ChatGPT Plus',[
  ['个人订阅 · 1 个月','单次购买，到期不自动续费。其余四档套餐暂不支持。'],
  ['核对账号','在授权页获取一次性授权码，粘贴后核对邮箱。邮箱不符时，请更换账号再继续。'],
  ['付款与领取','支付成功后，回到本页查看进度。如果出现领取按钮，请使用刚刚确认的账号领取。']
 ],'onyx')
 const back=add(body,'button',order?'返回订阅进度':'返回套餐选择','primary')
 back.onclick=()=>$('#details').close()
}
const planInfo=$('#planInfo')
const compact=matchMedia('(max-width:780px)')
function placePlanInfo(){
 const container=compact.matches?$('.layout'):$('.receipt')
 if(planInfo.parentNode!==container)container.prepend(planInfo)
}
placePlanInfo()
compact.addEventListener('change',placePlanInfo)
planInfo.onclick=showPlus
$('#plans').onclick=e=>{if(e.target.closest('.chosen'))showPlus()}
$('#how').onclick=()=>{
 const body=dialog('获取一次性授权码',[
  ['1 · 确认账号','打开授权页，在渠道页面确认接收订阅的账号。'],
  ['2 · 复制授权码','只复制 PLUS 开头的一次性授权码。不要复制登录数据、密码或浏览器中的其他内容。'],
  ['3 · 返回此页','粘贴授权码，核对显示的邮箱。若不一致，请更换账号，暂缓付款。']],'sky')
 if(catalog.open&&catalog.authorize&&!disconnected){
  const link=add(body,'a','前往授权页 ↗','primary');link.href=catalog.authorize;link.rel='noreferrer';link.target='_blank'
 }else add(body,'button','授权暂未开放','primary').disabled=true
}
$('#help').onclick=()=>{
 const body=dialog('常见问题',[
 ['目前可选择哪些套餐？','目前仅支持选择 Plus。可否付款请以页面显示的价格和状态为准。'],
 ['如何领取订阅？','支付确认后，本页自动显示进度。若出现领取按钮，请按提示完成领取，无需重复付款。'],
 ['付款后没有收到怎么办？','保留订单号，在原浏览器刷新本页。请勿清除网站数据或重复付款。'+(catalog.contact?' 联系方式 '+catalog.contact:'')]],'cloud')
 add(body,'a','仍需帮助？申请售后','primary').href='./support.html'
}
$('#terms').onclick=()=>dialog('购买须知',[
 ['订阅范围','仅包含所选账号一个月的 Plus 订阅。单次购买，到期不自动续订。可用地区和功能以服务提供方为准。'],
 ['核对与付款','请核准接收邮箱、金额和付款方式。支付完成后才提交订阅申请。没有核对清楚时请勿付款。'],
 ['交付与售后','以服务方确认生效为准。遇到重复付款、交付失败或退款问题，请保留订单号联系商家。'+(catalog.contact?' 联系方式 '+catalog.contact:'')]])
$('#privacy').onclick=()=>dialog('隐私说明',[
 ['核验信息','一次性授权码仅用于向签约渠道核验订阅资格。本站不要求登录密码或第三方登录凭据。'],
 ['售后资料','申请售后需要提交问题、邮箱和凭证图。用于定位问题和邮件回复，请先遮挡无关隐私。'],
 ['订单信息','为交付和售后，商家保存脱敏邮箱、订单信息、接收对象标识摘要、预留编号和收付款记录。支付渠道负责处理付款信息。'],
 ['浏览器记录','本站使用有效期 7 天的浏览器标识帮助你返回当前订单。请勿在公共设备上操作。'+(catalog.contact?' 联系方式 '+catalog.contact:'')]])
install(empty)
refresh()
window.addEventListener('focus',refresh)
window.addEventListener('pageshow',refresh)
let ticks=0
setInterval(()=>{
 if(binding&&binding.until<=Date.now()/1000&&!busy&&!order){reset();notice('授权已过期，请重新核验。',true);sync()}
 if(!document.hidden && (++ticks%5===0||order&&ticks%2===0))refresh()
},1000)
