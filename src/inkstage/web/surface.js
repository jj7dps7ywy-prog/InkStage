// No project text is interpreted as markup. Escape and Enter on initial focus are safe.
function inkConfirm(message, title="确认操作", accept="继续", cancel="取消", risk=false) {
  return new Promise(resolve=>{
    const box=document.createElement("dialog");
    box.className="ink-confirm";
    box.setAttribute("aria-labelledby","ink-confirm-title");
    box.setAttribute("aria-describedby","ink-confirm-info");
    box.innerHTML='<div class="ink-brand"><span class="ink-sign">墨</span>Inkstage</div>'+
      '<h2 id="ink-confirm-title"></h2><p id="ink-confirm-info"></p>'+
      '<div class="ink-actions"><button type="button" autofocus></button><button type="button" class="ink-ok"></button></div>';
    box.querySelector("h2").textContent=title;
    box.querySelector("p").textContent=message;
    const [back,ok]=box.querySelectorAll("button");
    back.textContent=cancel;
    ok.textContent=accept;
    ok.dataset.risk=String(risk);
    ok.onclick=()=>box.close("accept");
    back.onclick=()=>box.close();
    box.onclose=()=>{box.remove();resolve(box.returnValue==="accept")};
    document.body.append(box);
    box.showModal();
  });
}
function inkTheme(name, persist=false){
  let value=name;
  try { value ||= localStorage.getItem("inkstage-theme"); } catch {}
  if(!["ios","ios-dark","studio"].includes(value))value=matchMedia("(prefers-color-scheme: dark)").matches?"ios-dark":"ios";
  document.documentElement.dataset.theme=value;
  if(persist)try{localStorage.setItem("inkstage-theme",value)}catch{}
  return value;
}
