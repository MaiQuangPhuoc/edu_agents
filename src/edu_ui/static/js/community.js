(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const el = (tag, cls, text) => {const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;};
  const avatar = (user) => {
    if (user.picture) {const img=el('img','community-avatar');img.src=user.picture;img.alt='';img.referrerPolicy='no-referrer';return img;}
    const box=el('span','community-avatar', (user.name || 'U').charAt(0).toUpperCase());return box;
  };
  let selected=0;
  $('#star-picker').addEventListener('click', event => {
    const button=event.target.closest('[data-star]');if(!button)return;
    selected=Number(button.dataset.star);
    $('#star-picker').querySelectorAll('button').forEach(b=>b.classList.toggle('is-active',Number(b.dataset.star)<=selected));
  });
  $('#rating-form').addEventListener('submit', async event => {
    event.preventDefault();if(!selected){$('#rating-status').textContent='Hãy chọn số sao.';return;}
    const status=$('#rating-status');status.textContent='Đang lưu…';
    try {
      const response=await fetch('/api/community/rating',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({stars:selected,comment:$('#rating-comment').value})});
      const data=await response.json();if(!response.ok)throw new Error(data.detail||'Không thể lưu đánh giá.');
      status.textContent='Đã lưu đánh giá của bạn.';await load();
    } catch(error){status.textContent=error.message;}
  });
  async function load(){
    try {
      const response=await fetch('/api/community');const data=await response.json();if(!response.ok)throw new Error(data.detail||'Không thể tải cộng đồng.');
      $('#total-users').textContent=data.total_users;$('#total-users-hero').textContent=data.total_users;
      $('#total-ratings').textContent=data.total_ratings;$('#average-rating').textContent=data.average_rating.toFixed(1);
      $('#rating-stars').textContent='★'.repeat(Math.round(data.average_rating))+'☆'.repeat(5-Math.round(data.average_rating));
      const recent=$('#recent-users');recent.replaceChildren();
      data.recent_users.forEach(user=>{const card=el('article','community-user');card.append(avatar(user));      const copy=el('div','community-user-copy');copy.append(el('strong','',user.name),el('span','',user.class_level ? `Khối ${user.class_level}` : 'Chưa cập nhật khối'),el('span','',user.email));card.append(copy);recent.append(card);});
      if(!data.recent_users.length)recent.append(el('p','loading','Chưa có người dùng.'));
      const reviews=$('#reviews');reviews.replaceChildren();
      data.reviews.forEach(review=>{const card=el('article','review-card');const top=el('div','review-top');top.append(avatar(review));const copy=el('div','review-top-copy');copy.append(el('strong','',review.name),el('span','',review.class_level ? `Khối ${review.class_level}` : 'Chưa cập nhật khối'),el('span','',review.email));top.append(copy);top.append(el('span','review-stars','★'.repeat(review.stars)+'☆'.repeat(5-review.stars)));card.append(top);if(review.comment)card.append(el('p','',review.comment));reviews.append(card);});
      if(!data.reviews.length)reviews.append(el('p','loading','Chưa có đánh giá.'));
      if(data.my_rating){selected=data.my_rating.stars;$('#rating-comment').value=data.my_rating.comment||'';$('#star-picker').querySelectorAll('button').forEach(b=>b.classList.toggle('is-active',Number(b.dataset.star)<=selected));}
    } catch(error){$('#recent-users').textContent=error.message;$('#reviews').textContent=error.message;}
  }
  load();
})();
