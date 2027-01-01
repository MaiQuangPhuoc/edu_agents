(() => {
  'use strict';
  const status = document.querySelector('#plan-status');
  let current = 'free';
  async function load(){
    try {
      const response=await fetch('/api/auth/me');
      if(!response.ok)return;
      const user=await response.json();current=user.plan||'free';
      document.querySelector('#current-plan').textContent=current.toUpperCase();
      update();
    } catch {}
  }
  function update(){
    document.querySelectorAll('[data-select-plan]').forEach(button=>{
      const selected=button.dataset.selectPlan===current;
      button.classList.toggle('is-current',selected);
      button.textContent=selected?'Gói hiện tại':`Chọn ${button.dataset.selectPlan==='base'?'Base':button.dataset.selectPlan==='extended'?'Extended':'Advanced'}`;
    });
  }
  document.querySelectorAll('[data-select-plan]').forEach(button=>button.addEventListener('click',async()=>{
    const plan=button.dataset.selectPlan;
    status.textContent='Đang lưu gói…';
    try{
      const response=await fetch('/api/auth/plan',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({plan})});
      const data=await response.json();if(!response.ok)throw new Error(data.detail||'Không thể chọn gói.');
      current=data.plan;document.querySelector('#current-plan').textContent=current.toUpperCase();update();status.textContent='Đã lưu gói dịch vụ.';
    }catch(error){status.textContent=error.message;}
  }));
  load();
})();
