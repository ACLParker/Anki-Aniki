/* Anki Aniki notepad. The add-on owns the text: every edit is sent to it, shortly after typing stops,
   as pycmd("aniki:note_save:{gen, text}"). `gen` counts the wipes, so an edit that was already on
   its way when a new card wiped the pad cannot bring the old text back.                           */
(function () {
  "use strict";
  const pad = document.getElementById("pad");
  const init = window.__note || { text: "", gen: 0 };
  let gen = init.gen;
  let timer = null;

  function send() {
    clearTimeout(timer);
    timer = null;
    pycmd("aniki:note_save:" + JSON.stringify({ gen: gen, text: pad.value }));
  }

  pad.value = init.text;
  pad.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(send, 400);
  });
  pad.addEventListener("blur", () => { if (timer) send(); });
  window.addEventListener("focus", () => pad.focus());

  window.anikiNote = {
    // a new card's question is up: nothing written before it may stay on screen
    clear(newGen) {
      clearTimeout(timer);
      timer = null;
      gen = newGen;
      if (!pad.value) return;
      pad.value = "";
      pad.classList.remove("wiped");
      void pad.offsetWidth;                    // restart the animation
      pad.classList.add("wiped");
    },
    flush() { if (timer) send(); },
  };

  pad.focus();
  pad.setSelectionRange(pad.value.length, pad.value.length);
})();
