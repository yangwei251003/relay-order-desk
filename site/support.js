'use strict'
const $=s=>document.querySelector(s)
const form=$('#ticket'),file=$('#proof'),btn=$('#send'),email=$('#email'),issue=$('#issue')
const online=location.protocol.startsWith('http')&&!location.hostname.endsWith('.github.io')
let busy=false,uri='',valid=false,nonce='',probe=0
function error(t){$('#error').textContent=t}
function validEmail(){
 return email.validity.valid&&/^.+@[^@\s]+\.[^@\s]+$/.test(email.value.trim())
}
function showEmailError(invalid){
 $('#mailError').hidden=!invalid
 email.setAttribute('aria-invalid',String(invalid))
}
email.onblur=()=>showEmailError(!!email.value&&!validEmail())
email.oninput=()=>showEmailError(false)
function update(){
 $('#count').textContent=issue.value.length+' / 2000'
 btn.disabled=busy||!online||!valid||!issue.value.trim()||!validEmail()
}
function clear(){
 if(!busy)nonce=''
 probe++;valid=false;file.value=''
 if(uri)URL.revokeObjectURL(uri)
 uri='';$('#preview').removeAttribute('src');$('#preview').hidden=true
 $('.prompt').hidden=false;$('#chosen').hidden=true;update()
}
async function photo(){
 if(!online||busy)return
 nonce=''
 const f=file.files[0];valid=false;update()
 if(!f){clear();return}
 if(!['image/jpeg','image/png','image/webp'].includes(f.type)||f.size>5242880||!f.size){
  clear();error('请上传一张不超过 5 MB 的 JPG、PNG 或 WebP 图片。');return
 }
 const id=++probe
 if(uri)URL.revokeObjectURL(uri)
 uri=URL.createObjectURL(f)
 const img=$('#preview')
 img.src=uri
 try{
  await img.decode()
  if(probe!==id)return
  if(img.naturalWidth*img.naturalHeight>20000000||Math.max(img.naturalWidth,img.naturalHeight)>12000)throw Error()
  img.hidden=false;$('.prompt').hidden=true;$('#chosen').hidden=false
  $('#filename').textContent=f.name+' · '+Math.ceil(f.size/1024)+' KB'
  error('');valid=true;update()
 }catch{
  if(probe===id){clear();error('图片无法读取或分辨率过大，请更换截图。')}
 }
}
file.onchange=photo
$('#remove').onclick=()=>{clear();error('');file.focus()}
const drop=$('#drop')
drop.ondragover=e=>{e.preventDefault();drop.classList.add('drag')}
drop.ondragleave=()=>drop.classList.remove('drag')
drop.ondrop=e=>{
 e.preventDefault();drop.classList.remove('drag')
 if(!online||busy)return
 if(e.dataTransfer.files.length!==1){clear();error('请只选择一张图片。');return}
 file.files=e.dataTransfer.files;photo()
}
form.oninput=()=>{if(!busy)nonce='';update()}
form.onsubmit=async e=>{
 e.preventDefault();update()
 if(btn.disabled||!form.reportValidity())return
 const data=new FormData(form)
 nonce ||= crypto.randomUUID()
 busy=true
 for(const el of form.elements)el.disabled=true
 error('');btn.textContent='正在提交…'
 try{
  const res=await fetch('/api/support',{method:'POST',body:data,headers:{'X-Relay':'1','X-Request-ID':nonce},cache:'no-store'})
  const r=await res.json()
  if(!res.ok)throw Error(r.error||'请检查问题、邮箱和图片是否都填写正确。')
  if(!/^AS[A-F0-9]{14}$/.test(r.number))throw Error('暂时无法确认，请稍后在本页重试。')
  $('#number').textContent=r.number
  $('.title').hidden=true;$('.notes').hidden=true;$('.layout').classList.add('complete')
  form.reset();clear();form.hidden=true;$('#done').hidden=false
  $('#done').scrollIntoView({block:'center'})
 }catch(e){
  error(e instanceof TypeError||e instanceof SyntaxError?'连接异常，请稍后在本页重试。':e.message)
  for(const el of form.elements)el.disabled=false
  btn.textContent='提交售后申请';busy=false;update()
 }
}
$('#copy').onclick=async()=>{
 try{await navigator.clipboard.writeText($('#number').textContent);$('#copy').textContent='已复制'}
 catch{error('请手动复制编号');$('#copy').textContent='请手动复制'}
}
if(!online){
 for(const el of form.elements)el.disabled=true
 error('当前为静态页面，无法提交申请。请返回原购买网站申请售后。')
}
update()
