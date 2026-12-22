// تحسينات للواجهة فقط؛ كل العمليات تُنفَّذ وتُفحص في الخادم
const menu = document.querySelector('.menu');
menu.addEventListener('click', () => menu.setAttribute('aria-expanded', document.querySelector('#nav').classList.toggle('open')));

document.addEventListener('submit', (e) => {
  if (e.target.dataset.confirm && !confirm(e.target.dataset.confirm)) e.preventDefault();
});
document.addEventListener('change', (e) => {
  if (e.target.id === 'photo' && e.target.files[0]) {
    const preview = document.querySelector('#preview');
    preview.src = URL.createObjectURL(e.target.files[0]);
    preview.hidden = false;
  }
});
const shareBtn = document.getElementById('share-btn');
if (shareBtn) {
  shareBtn.addEventListener('click', async () => {
    try {
      if (navigator.share) {
        await navigator.share({ title: document.title, url: location.href });
      } else {
        await navigator.clipboard.writeText(location.href);
        shareBtn.textContent = 'تم نسخ الرابط';
      }
    } catch (e) {}
  });
}
