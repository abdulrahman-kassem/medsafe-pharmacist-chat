/* MedSafe chat client: session, conversation rendering, loading and error states. */
(function () {
  "use strict";

  var chat = document.getElementById("chat");
  var form = document.getElementById("composer");
  var input = document.getElementById("input");
  var send = document.getElementById("send");
  var strip = document.getElementById("state-strip");

  var SESSION_KEY = "medsafe.chat.session";
  var sessionId = loadSession();
  var busy = false;

  function loadSession() {
    var id = null;
    try { id = window.localStorage.getItem(SESSION_KEY); } catch (e) { id = null; }
    if (!id) {
      id = (window.crypto && window.crypto.randomUUID)
        ? window.crypto.randomUUID()
        : "s-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
      try { window.localStorage.setItem(SESSION_KEY, id); } catch (e) {}
    }
    return id;
  }

  function scrollDown() {
    window.requestAnimationFrame(function () {
      chat.scrollTop = chat.scrollHeight;
    });
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function addTurn(role) {
    var turn = el("div", "turn " + role);
    chat.appendChild(turn);
    return turn;
  }

  function addUser(text) {
    var turn = addTurn("user");
    var bubble = el("div", "bubble bubble-user");
    bubble.textContent = text;
    turn.appendChild(bubble);
    scrollDown();
  }

  function addBotText(text, chips) {
    var turn = addTurn("bot");
    var bubble = el("div", "bubble bubble-bot");
    text.split("\n").forEach(function (line, i) {
      bubble.appendChild(el("p", null, line));
    });
    turn.appendChild(bubble);
    if (chips && chips.length) turn.appendChild(chipRow(chips));
    scrollDown();
    return turn;
  }

  function chipRow(chips) {
    var row = el("div", "chips");
    chips.forEach(function (label) {
      var chip = el("button", "chip", label);
      chip.type = "button";
      chip.addEventListener("click", function () { submit(label); });
      row.appendChild(chip);
    });
    return row;
  }

  function addCard(card) {
    var article = el("article", "card sev-" + card.severity);
    var head = el("div", "card-head");
    head.appendChild(el("span", "pill sev-" + card.severity, card.severity_ar));
    head.appendChild(el("h3", null, card.title));
    article.appendChild(head);

    if (card.mechanism_ar) {
      var sec = el("section");
      sec.appendChild(el("h4", null, "السبب"));
      sec.appendChild(el("p", null, card.mechanism_ar));
      article.appendChild(sec);
    }
    if (card.management_ar) {
      var mg = el("section");
      mg.appendChild(el("h4", null, "تعمل إيه"));
      mg.appendChild(el("p", null, card.management_ar));
      article.appendChild(mg);
    }
    if (card.alternative) {
      var alt = el("section", "alt");
      alt.appendChild(el("h4", null, "بديل من الكتالوج المصري"));
      var line = el("p");
      var name = card.alternative.brand_ar
        ? card.alternative.brand_ar + " (" + card.alternative.name_ar + ")"
        : card.alternative.name_ar;
      var strong = el("b", null, name);
      line.appendChild(strong);
      line.appendChild(document.createTextNode(" — " + (card.alternative.note_ar || "")));
      alt.appendChild(line);
      article.appendChild(alt);
    }
    if (card.missing_ar) {
      article.appendChild(el("div", "warn",
        "النص العربي للقاعدة دي لسه مش مكتوب، فمش هخمّن. راجع القاعدة بالإنجليزي في /data."));
    }
    var foot = el("footer");
    foot.appendChild(el("span", null, card.kind_ar));
    foot.appendChild(el("code", null, card.rule_id));
    article.appendChild(foot);
    return article;
  }

  function addBotMessage(msg) {
    if (msg.cards && msg.cards.length) {
      var turn = addTurn("bot");
      var bubble = el("div", "bubble bubble-bot");
      bubble.appendChild(el("p", null, msg.text));
      turn.appendChild(bubble);
      msg.cards.forEach(function (card) { turn.appendChild(addCard(card)); });
      if (msg.chips && msg.chips.length) turn.appendChild(chipRow(msg.chips));
      scrollDown();
      return;
    }
    addBotText(msg.text || "", msg.chips || []);
  }

  function showTyping() {
    var turn = addTurn("bot");
    turn.id = "typing";
    var bubble = el("div", "bubble bubble-bot typing");
    bubble.appendChild(el("span"));
    bubble.appendChild(el("span"));
    bubble.appendChild(el("span"));
    turn.appendChild(bubble);
    scrollDown();
    return turn;
  }

  function hideTyping(node) {
    if (node && node.parentNode) node.parentNode.removeChild(node);
  }

  function showError(text, retryText) {
    var turn = addTurn("bot");
    var bubble = el("div", "bubble bubble-error");
    bubble.appendChild(el("p", null, text));
    if (retryText) {
      var retry = el("button", null, "جرّب تاني");
      retry.type = "button";
      retry.addEventListener("click", function () {
        if (turn.parentNode) turn.parentNode.removeChild(turn);
        submit(retryText);
      });
      bubble.appendChild(retry);
    }
    turn.appendChild(bubble);
    scrollDown();
  }

  function renderState(state) {
    strip.innerHTML = "";
    if (!state || !state.drugs || !state.drugs.length) {
      strip.hidden = true;
      return;
    }
    state.drugs.forEach(function (drug) {
      var chip = el("span", "drug-chip");
      chip.appendChild(el("span", null, drug.label));
      var remove = el("button", null, "×");
      remove.type = "button";
      remove.setAttribute("aria-label", "شيل " + drug.label);
      remove.addEventListener("click", function () { submit("شيل " + drug.generic); });
      chip.appendChild(remove);
      strip.appendChild(chip);
    });
    strip.hidden = false;
  }

  function setBusy(value) {
    busy = value;
    send.disabled = value;
    input.disabled = value;
  }

  function submit(text) {
    var message = (text !== undefined ? text : input.value).trim();
    if (!message || busy) return;

    addUser(message);
    if (text === undefined) {
      input.value = "";
      autoGrow();
    }
    setBusy(true);
    var typing = showTyping();

    window.fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, text: message })
    })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (data) {
        hideTyping(typing);
        (data.messages || []).forEach(addBotMessage);
        renderState(data.state);
      })
      .catch(function () {
        hideTyping(typing);
        showError("مش قادر أوصل للسيرفر دلوقتي. اتأكد إن التطبيق شغال وجرّب تاني.", message);
      })
      .then(function () {
        setBusy(false);
        input.focus();
      });
  }

  function autoGrow() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 132) + "px";
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    submit();
  });

  input.addEventListener("input", autoGrow);

  input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  });

  Array.prototype.forEach.call(document.querySelectorAll(".chip[data-chip]"), function (chip) {
    chip.addEventListener("click", function () { submit(chip.getAttribute("data-chip")); });
  });

  input.focus();
  scrollDown();
})();
