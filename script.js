const play=document.querySelector('#play'), motion=document.querySelector('#motion'), still=document.querySelector('#still');
play.addEventListener('click',()=>{const active=play.getAttribute('aria-pressed')==='true';play.setAttribute('aria-pressed',String(!active));still.hidden=!active;motion.hidden=active;play.textContent=active?'Play demo ▶':'Pause demo ■';});
