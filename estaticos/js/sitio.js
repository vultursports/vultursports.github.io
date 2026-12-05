// Base común: cada parte del sitio se registra con VS.alCargar(fn). La función corre al abrir la página.
const VS = (window.VS = window.VS || { inits: [], timers: [] });
VS.alCargar = (fn) => { VS.inits.push(fn); fn(); };
VS.cadaTanto = (fn, ms) => VS.timers.push(setInterval(fn, ms));
// Preferencias de cada visitante (filtros, pestañas). Si el navegador no deja guardar, no pasa nada.
VS.guardar = (k, v) => { try { localStorage.setItem("vs:" + k, JSON.stringify(v)); } catch (e) { /* sin guardar */ } };
VS.recordar = (k) => { try { return JSON.parse(localStorage.getItem("vs:" + k)); } catch (e) { return null; } };
VS.esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
// "Noche" de juego en hora argentina: lo jugado hasta las 6 de la mañana cuenta para la noche anterior.
VS.nocheHoy = () => new Date(Date.now() - 9 * 36e5).toISOString().slice(0, 10);
// Día del calendario en hora argentina: para lo que se le muestra a la gente como "hoy"
VS.diaHoy = () => new Date(Date.now() - 3 * 36e5).toISOString().slice(0, 10);

// Próximo partido: cada tarjeta muestra la cuenta regresiva; cuando un partido empieza, su tarjeta dice
// "En juego" durante 30 minutos como máximo, o hasta que empieza el siguiente de esa noche (data-fin)
// y después la página pasa sola al siguiente partido.
// En las listas, un partido que ya empezó y no tiene resultado muestra "?" con "Ver detalles".
VS.alCargar(() => {
  const EN_JUEGO = 30 * 60e3; // por si falta data-fin
  const tarjetas = [...document.querySelectorAll(".tarjeta-proximo")];
  const vacia = document.querySelector(".proximo.vacio");
  const tick = () => {
    const ahora = Date.now();
    const fin = (t) => (t.dataset.fin ? new Date(t.dataset.fin).getTime() : new Date(t.dataset.inicio).getTime() + EN_JUEGO);
    const actual = tarjetas.find((t) => fin(t) > ahora);
    const cambio = actual && actual.hidden;
    tarjetas.forEach((t) => (t.hidden = t !== actual));
    if (cambio && VS.ajustarNombres) VS.ajustarNombres();
    if (vacia) vacia.hidden = Boolean(actual);
    if (actual) {
      const out = actual.querySelector(".cuenta");
      const ms = new Date(actual.dataset.inicio).getTime() - ahora;
      out.classList.toggle("jugando", ms <= 0);
      if (ms <= 0) out.textContent = "En juego";
      else {
        const d = Math.floor(ms / 864e5), h = Math.floor(ms / 36e5) % 24, m = Math.floor(ms / 6e4) % 60;
        out.textContent = d > 0 ? `Faltan ${d} d ${h} h` : h > 0 ? `Faltan ${h} h ${String(m).padStart(2, "0")} min` : `Faltan ${m} min`;
      }
    }
    document.querySelectorAll("li.partido[data-inicio], .proximo-titulo [data-inicio]").forEach((el) => {
      const empezo = new Date(el.dataset.inicio).getTime() <= ahora;
      const antes = el.querySelector(".antes"), pend = el.querySelector(".pendiente, .pendiente-txt");
      if (antes) antes.hidden = empezo;
      if (pend) pend.hidden = !empezo;
    });
  };
  tick();
  VS.cadaTanto(tick, 30e3);
});

// Nombres de los equipos en la tarjeta del partido: si un nombre de una sola palabra no entra en su
// columna (DEPORTIVOFUMETA en un celular, o la letra de reserva más ancha si la del sitio no llegó a
// cargar), se achica la letra hasta que entre, en vez de cortar la palabra al medio. Mínimo 11 px.
// Los dos nombres de la tarjeta quedan siempre del mismo tamaño: el del que más necesita achicarse.
VS.ajustarNombres = () => {
  document.querySelectorAll(".duelo").forEach((duelo) => {
    const nombres = [...duelo.querySelectorAll(".nombre-eq")];
    if (!nombres.length || !duelo.offsetWidth) return;  // tarjeta oculta: se ajusta cuando se muestra
    nombres.forEach((el) => { el.style.fontSize = ""; el.style.overflowWrap = "normal"; });
    const base = parseFloat(getComputedStyle(nombres[0]).fontSize);
    // el nombre se estira con su texto: se compara con el ancho de su columna
    const sobra = (el) => el.scrollWidth > el.parentElement.clientWidth + 1;
    let px = base;
    for (const el of nombres) {
      while (sobra(el) && px > 11) { px -= 0.5; el.style.fontSize = px + "px"; }
    }
    nombres.forEach((el) => {
      el.style.fontSize = px < base ? px + "px" : "";
      if (sobra(el)) el.style.overflowWrap = "";  // ni así entra: se parte como antes
    });
  });
};
VS.alCargar(() => {
  VS.ajustarNombres();
  if (document.fonts) document.fonts.ready.then(VS.ajustarNombres);
});
let vsAncho = window.innerWidth;
window.addEventListener("resize", () => { if (window.innerWidth !== vsAncho) { vsAncho = window.innerWidth; VS.ajustarNombres(); } });

// En vivo en Twitch: se consulta si algún canal del club está transmitiendo y, solo en ese caso,
// se muestra el reproductor oficial de Twitch. (Prueba: agregar ?vivo=nombre_de_canal a la URL.)
VS.alCargar(() => {
  const caja = document.querySelector(".en-vivo");
  if (!caja) return;
  const prueba = new URLSearchParams(location.search).get("vivo");
  const canales = prueba ? [{ canal: prueba, jugador: prueba }] : JSON.parse(caja.dataset.canales || "[]");
  let mostrando = null;

  // Pantalla encendida mientras se mira la transmisión (como YouTube): se pide al navegador que no
  // apague la pantalla solo mientras el video se reproduce. El navegador la suelta sola al cambiar de
  // pestaña o bloquear el celular; al volver, si sigue reproduciéndose, se vuelve a pedir.
  let reproduciendo = false, bloqueo = null;
  const pantalla = async () => {
    if (!("wakeLock" in navigator)) return;
    try {
      if (reproduciendo && !bloqueo && document.visibilityState === "visible") {
        bloqueo = await navigator.wakeLock.request("screen");
        bloqueo.addEventListener("release", () => { bloqueo = null; });
      } else if (!reproduciendo && bloqueo) {
        const b = bloqueo; bloqueo = null; await b.release();
      }
    } catch (e) { bloqueo = null; /* sin permiso o batería baja: la pantalla se apaga como siempre */ }
  };
  const reproduce = (si) => { reproduciendo = si; pantalla(); };
  document.addEventListener("visibilitychange", pantalla);

  // Reproductor oficial de Twitch con su API (avisa cuándo se reproduce o se pausa). Si no carga,
  // queda el reproductor simple y se considera "mirando" cuando la persona toca el video.
  let apiTwitch = null;
  const cargarApi = () => (apiTwitch ??= new Promise((ok, mal) => {
    if (window.Twitch && window.Twitch.Player) return ok();
    const s = document.createElement("script");
    s.src = "https://player.twitch.tv/js/embed/v1.js";
    s.onload = () => (window.Twitch && window.Twitch.Player ? ok() : mal());
    s.onerror = mal;
    document.head.appendChild(s);
  }));
  const video = caja.querySelector(".envivo-video");
  const poner = async (canal) => {
    reproduce(false);
    video.innerHTML = "";
    try {
      await cargarApi();
      if (mostrando !== canal) return;
      const destino = document.createElement("div");
      destino.id = "envivo-player";
      video.appendChild(destino);
      const p = new window.Twitch.Player(destino.id, { channel: canal, parent: [location.hostname], muted: true, width: "100%", height: "100%" });
      p.addEventListener(window.Twitch.Player.PLAYING, () => reproduce(true));
      [window.Twitch.Player.PAUSE, window.Twitch.Player.ENDED, window.Twitch.Player.OFFLINE]
        .forEach((ev) => ev && p.addEventListener(ev, () => reproduce(false)));
    } catch (e) {
      if (mostrando !== canal) return;
      video.innerHTML =
        `<iframe src="https://player.twitch.tv/?channel=${encodeURIComponent(canal)}&parent=${location.hostname}&muted=true" title="Transmisión de ${VS.esc(canal)} en Twitch" allowfullscreen></iframe>`;
    }
  };
  // Reproductor simple: tocar el video pasa el foco al reproductor (la página pierde el foco)
  window.addEventListener("blur", () => {
    const f = document.activeElement;
    if (f && f.tagName === "IFRAME" && video.contains(f) && !window.Twitch?.Player) reproduce(true);
  });

  const revisar = async () => {
    for (const { canal, jugador } of canales) {
      let vivo = false;
      try {
        const r = await fetch(`https://decapi.me/twitch/uptime/${encodeURIComponent(canal)}`);
        const t = (await r.text()).toLowerCase();
        vivo = r.ok && !t.includes("offline") && !t.includes("error") && !t.includes("not found");
      } catch (e) { vivo = false; }
      if (vivo) {
        if (mostrando !== canal) {
          mostrando = canal;
          caja.querySelector(".envivo-quien").textContent = `${jugador || canal} está transmitiendo ahora.`;
          caja.querySelector(".envivo-link").href = `https://www.twitch.tv/${canal}`;
          caja.hidden = false;
          poner(canal);
        }
        return;
      }
    }
    if (mostrando) { caja.hidden = true; video.innerHTML = ""; mostrando = null; reproduce(false); }
  };
  revisar();
  VS.cadaTanto(revisar, 120e3);
});

// Calendario: pestañas Próximos/Jugados y filtro por liga
VS.alCargar(() => {
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  const elegir = (tab, recordar) => {
    tabs.forEach((t) => {
      const activo = t === tab;
      t.setAttribute("aria-selected", activo);
      document.getElementById(t.getAttribute("aria-controls")).hidden = !activo;
    });
    if (recordar && tab.closest(".selector-comp")) history.replaceState(null, "", "#" + tab.getAttribute("aria-controls"));
    if (recordar) VS.guardar(tab.closest(".selector-comp") ? "tabla" : "cal-tab", tab.getAttribute("aria-controls"));
  };
  tabs.forEach((tab) => tab.addEventListener("click", () => elegir(tab, true)));
  // Abrir directo una competencia: tablas.html#comp-...
  const desdeUrl = location.hash && tabs.find((t) => "#" + t.getAttribute("aria-controls") === location.hash);
  const guardada = !desdeUrl && tabs.find((t) => [VS.recordar("tabla"), VS.recordar("cal-tab")].includes(t.getAttribute("aria-controls")));
  if (desdeUrl || guardada) elegir(desdeUrl || guardada, false);

  // Tablas ordenables (Jugadores)
  document.querySelectorAll("table.ordenable:not(#tabla-plantel)").forEach((tabla) => {
    const ths = [...tabla.querySelectorAll("thead th")];
    ths.forEach((th, i) => {
      const b = th.querySelector("button");
      if (!b) return;
      b.addEventListener("click", () => {
        const asc = th.getAttribute("aria-sort") === "descending";
        ths.forEach((x) => x.removeAttribute("aria-sort"));
        th.setAttribute("aria-sort", asc ? "ascending" : "descending");
        const cuerpo = tabla.tBodies[0];
        const val = (tr) => parseFloat(tr.children[i].dataset.v || "0");
        [...cuerpo.rows].sort((a, b2) => (asc ? val(a) - val(b2) : val(b2) - val(a))).forEach((tr) => cuerpo.appendChild(tr));
      });
    });
  });

  const checks = [...document.querySelectorAll(".filtros input")];
  if (!checks.length) return;
  const aplicar = () => {
    const on = new Set(checks.filter((c) => c.checked).map((c) => c.value));
    document.querySelectorAll(".partido[data-liga]").forEach((li) => { li.hidden = !on.has(li.dataset.liga); });
    // Ocultar el título de la noche si no le queda ningún partido visible
    document.querySelectorAll(".noche").forEach((h) => {
      const ul = h.nextElementSibling;
      h.hidden = ul && ![...ul.children].some((li) => !li.hidden);
      if (ul) ul.hidden = h.hidden;
    });
  };
  checks.forEach((c) => c.addEventListener("change", () => {
    VS.guardar("cal-ligas-off", checks.filter((x) => !x.checked).map((x) => x.value));
    aplicar();
    if (VS.dibujarMes) VS.dibujarMes();
  }));
  const apagadas = VS.recordar("cal-ligas-off") || [];
  if (apagadas.length && apagadas.length < checks.length) {
    checks.forEach((c) => (c.checked = !apagadas.includes(c.value)));
    aplicar();
  }
});

// "Hoy", "Mañana" y "Ayer" en los títulos de cada noche (se calcula en el navegador para que esté al día).
// Va por el día del calendario en hora argentina, no por la "noche" de juego: a las 00:30 del martes,
// la noche del martes es "Hoy" (no "Mañana") y la del lunes, "Ayer".
VS.alCargar(() => {
  const hoy = Date.parse(VS.diaHoy());
  document.querySelectorAll(".noche[data-noche]").forEach((h) => {
    if (!h.dataset.txt) h.dataset.txt = h.textContent.trim();
    const rel = { 0: "Hoy", 1: "Mañana", "-1": "Ayer" }[Math.round((Date.parse(h.dataset.noche) - hoy) / 864e5)];
    const t = h.dataset.txt;
    h.textContent = rel ? `${rel}, ${t.charAt(0).toLowerCase()}${t.slice(1)}` : t;
  });
});

// Barra superior: se esconde al bajar y vuelve al subir. Botón para volver arriba en páginas largas.
(() => {
  const cab = document.getElementById("cabecera"), arriba = document.getElementById("arriba");
  let ultimo = scrollY, pendiente = false;
  addEventListener("scroll", () => {
    if (pendiente) return;
    pendiente = true;
    requestAnimationFrame(() => {
      const y = scrollY;
      if (cab && Math.abs(y - ultimo) > 6) {
        cab.classList.toggle("oculta", y > ultimo && y > 140 && !document.querySelector("dialog[open]"));
        ultimo = y;
      }
      if (arriba) arriba.hidden = y < innerHeight * 1.5;
      pendiente = false;
    });
  }, { passive: true });
  if (arriba) arriba.addEventListener("click", () => scrollTo({ top: 0, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }));
})();

// Buscador de jugadores y rivales (atajo en la computadora: tecla /)
(() => {
  const dlg = document.getElementById("buscador"), btn = document.getElementById("btn-buscar");
  if (!dlg || !btn) return;
  if (!dlg.showModal) { btn.hidden = true; return; }
  const inp = document.getElementById("buscar-txt"), res = document.getElementById("buscar-res");
  const norm = (s) => String(s).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]/g, "");
  let datos = null;
  const cargar = () => datos || (datos = fetch("/buscar.json").then((r) => r.json())
    .then((l) => l.map((x) => ({ ...x, k: [x.n, ...(x.o || [])].map(norm) })))
    .catch(() => { datos = null; return []; }));
  const pintar = async () => {
    const q = norm(inp.value), l = await cargar();
    if (!q) { res.innerHTML = ""; return; }
    const empieza = (x) => (x.k.some((k) => k.startsWith(q)) ? 0 : 1);
    const hallados = l.filter((x) => x.k.some((k) => k.includes(q)))
      .sort((a, b) => empieza(a) - empieza(b) || (a.t === b.t ? a.n.localeCompare(b.n) : a.t === "Jugador" ? -1 : 1)).slice(0, 12);
    res.innerHTML = hallados.length
      ? hallados.map((x) => `<li><a href="${x.u}"><span>${VS.esc(x.n)}</span><small>${x.t}</small></a></li>`).join("")
      : `<li class="sin-res">No encontramos «${VS.esc(inp.value)}».</li>`;
  };
  const abrir = () => { dlg.showModal(); inp.select(); cargar(); };
  btn.addEventListener("click", abrir);
  inp.addEventListener("input", pintar);
  inp.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const a = res.querySelector("a");
    if (a) location.href = a.href;
  });
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !dlg.open && !/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName)) { e.preventDefault(); abrir(); }
  });
})();

// Compartir partido o jugador (WhatsApp, etc.); si el navegador no puede, copia el enlace
VS.alCargar(() => {
  document.querySelectorAll(".compartir").forEach((b) => {
    if (!navigator.share && !(navigator.clipboard && window.isSecureContext)) return;
    b.hidden = false;
    b.addEventListener("click", async () => {
      if (navigator.share) {
        try { await navigator.share({ title: document.title, url: location.href }); } catch (e) { /* cancelado */ }
        return;
      }
      try {
        await navigator.clipboard.writeText(location.href);
        b.textContent = "Enlace copiado";
        setTimeout(() => (b.textContent = "Compartir"), 2000);
      } catch (e) { /* sin permiso */ }
    });
  });
});

// Tablas: en la computadora, ver todas las competencias juntas (se recuerda la elección)
VS.alCargar(() => {
  const b = document.getElementById("ver-todas");
  if (!b) return;
  const pag = b.closest(".pagina");
  const paneles = [...pag.querySelectorAll('.comp[role="tabpanel"]')];
  const tabs = [...pag.querySelectorAll('.selector-comp [role="tab"]')];
  // Todas juntas: dos columnas tipo collage; cada tabla va a la columna más corta, en orden,
  // así una competencia larga (por ejemplo, una copa con eliminatorias) no deja huecos al lado.
  const marca = document.createComment("tablas");
  paneles[0].before(marca);
  let cols = null;
  const repartir = (on) => {
    if (cols) { paneles.forEach((p) => marca.parentNode.insertBefore(p, marca)); cols.remove(); cols = null; }
    if (!on) return;
    cols = document.createElement("div");
    cols.className = "juntas-cols";
    const c = [document.createElement("div"), document.createElement("div")];
    c.forEach((x) => cols.appendChild(x));
    marca.after(cols);
    paneles.forEach((p) => (c[0].offsetHeight <= c[1].offsetHeight ? c[0] : c[1]).appendChild(p));
  };
  const poner = (on) => {
    b.setAttribute("aria-pressed", on);
    b.textContent = on ? "Ver de a una" : "Ver todas juntas";
    pag.classList.toggle("todas-juntas", on);
    const sel = tabs.find((t) => t.getAttribute("aria-selected") === "true") || tabs[0];
    paneles.forEach((p) => (p.hidden = !on && p.id !== sel.getAttribute("aria-controls")));
    repartir(on);
  };
  b.addEventListener("click", () => {
    const on = b.getAttribute("aria-pressed") !== "true";
    poner(on);
    VS.guardar("tablas-juntas", on);
  });
  // Solo en pantallas anchas: si la ventana se achica (o se gira la tablet) se vuelve a ver de a una
  const ancha = matchMedia("(min-width: 1000px)");
  if (VS.recordar("tablas-juntas") && ancha.matches) poner(true);
  ancha.addEventListener("change", () => poner(ancha.matches && !!VS.recordar("tablas-juntas")));
});

// Calendario: vista de mes (computadora). Respeta el filtro de ligas.
VS.alCargar(() => {
  const cont = document.getElementById("vista-mes"), nodo = document.getElementById("datos-cal");
  if (!cont || !nodo) return;
  const ps = JSON.parse(nodo.textContent);
  const botones = [...document.querySelectorAll(".vista-cal [data-vista]")];
  const seg = document.getElementById("seg-lista");
  const listas = ["lista-proximos", "lista-jugados"].map((id) => document.getElementById(id));
  const MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"];
  const DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];
  const pad = (n) => String(n).padStart(2, "0");
  const hoy0 = VS.diaHoy();
  let mes = [+hoy0.slice(0, 4), +hoy0.slice(5, 7) - 1];
  const dibujar = () => {
    if (cont.hidden) return;
    const [a, m] = mes, hoy = VS.diaHoy();
    const on = new Set([...document.querySelectorAll(".filtros input")].filter((c) => c.checked).map((c) => c.value));
    const porDia = {};
    ps.forEach((p) => { if (on.has(p.liga)) (porDia[p.noche] = porDia[p.noche] || []).push(p); });
    const vacias = (new Date(Date.UTC(a, m, 1)).getUTCDay() + 6) % 7, dias = new Date(Date.UTC(a, m + 1, 0)).getUTCDate();
    let celdas = '<div class="dia-mes fuera"></div>'.repeat(vacias);
    for (let d = 1; d <= dias; d++) {
      const iso = `${a}-${pad(m + 1)}-${pad(d)}`, lista = porDia[iso] || [];
      celdas += `<div class="dia-mes${iso === hoy ? " hoy" : ""}"><span class="dm-num">${d}</span>` + lista.map((p) =>
        `<a class="dm-p liga-${p.liga}${p.res ? " r-" + p.res : ""}" href="${p.pagina}" title="${VS.esc(p.corto)}, ${p.hora} vs ${VS.esc(p.rival)}">` +
        `<span class="dm-h">${p.res ? `${p.gf}–${p.gc}` : p.hora}</span><span class="dm-r">${VS.esc(p.rival)}</span></a>`).join("") + `</div>`;
    }
    cont.innerHTML = `<div class="mes-enc"><button type="button" data-d="-1" aria-label="Mes anterior">‹</button>` +
      `<h2>${MESES[m]} ${a}</h2><button type="button" data-d="1" aria-label="Mes siguiente">›</button></div>` +
      `<div class="grilla-mes">${DIAS.map((x) => `<div class="dm-dia">${x}</div>`).join("")}${celdas}</div>`;
    cont.querySelectorAll("[data-d]").forEach((b) => b.addEventListener("click", () => {
      let [a2, m2] = mes;
      m2 += +b.dataset.d;
      if (m2 < 0) { m2 = 11; a2--; }
      if (m2 > 11) { m2 = 0; a2++; }
      mes = [a2, m2];
      dibujar();
    }));
  };
  VS.dibujarMes = dibujar;
  const poner = (v) => {
    const enMes = v === "mes";
    botones.forEach((b) => b.setAttribute("aria-pressed", b.dataset.vista === v));
    cont.hidden = !enMes;
    if (seg) seg.hidden = enMes;
    const sel = seg && seg.querySelector('[aria-selected="true"]');
    listas.forEach((l) => (l.hidden = enMes || Boolean(sel && l.id !== sel.getAttribute("aria-controls"))));
    dibujar();
  };
  botones.forEach((b) => b.addEventListener("click", () => { poner(b.dataset.vista); VS.guardar("cal-vista", b.dataset.vista); }));
  if (VS.recordar("cal-vista") === "mes" && matchMedia("(min-width: 760px)").matches) poner("mes");
});

// Gráfico de notas del jugador: al pasar el mouse (o tocar una vez) muestra el partido; segundo toque lo abre
VS.alCargar(() => {
  const fig = document.querySelector(".grafico-notas");
  if (!fig) return;
  const info = fig.querySelector(".gn-info"), base = info.textContent;
  let activo = null;
  const mostrar = (a, toque) => {
    fig.querySelectorAll(".gn-pt.activo").forEach((x) => x.classList.remove("activo"));
    activo = a;
    if (!a) { info.textContent = base; return; }
    a.classList.add("activo");
    info.textContent = a.dataset.txt + (toque ? ". Toca de nuevo para abrir el partido." : ".");
  };
  fig.querySelectorAll(".gn-pt").forEach((a) => {
    a.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") mostrar(a, false); });
    a.addEventListener("focus", () => mostrar(a, false));
    a.addEventListener("click", (e) => {
      if (e.pointerType && e.pointerType !== "mouse" && activo !== a) { e.preventDefault(); mostrar(a, true); }
    });
  });
  fig.querySelector("svg").addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") mostrar(null); });
});
