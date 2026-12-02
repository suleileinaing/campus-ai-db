// 성적 조회 화면(content.js)과 수강신청 내역 화면(courses.js)이 함께 쓰는 도구.
// 두 화면에서 읽은 내용은 chrome.storage.session(브라우저를 닫으면 사라짐)에 모아 두었다가 한 번에 보낸다.
(function () {
  if (window.KUONG) return;

  const norm = (s) => (s || "").replace(/\s+/g, "");
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  // 우리 DB 에서 학부 아래에 있는 학과. 첫 화면에 학부만 나오면 둘 중 무엇인지 묻는다.
  const MAJORS_BY_SCHOOL = { "컴퓨터공학부": ["컴퓨터공학과", "인공지능학과"] };

  function headers(table) {
    const row = table.tHead?.rows[table.tHead.rows.length - 1] || table.rows[0];
    if (!row) return [];
    const out = [];
    for (const c of row.cells) for (let k = 0; k < (c.colSpan || 1); k++) out.push(norm(c.innerText));
    return out;
  }
  function findTable(word) {
    return [...document.querySelectorAll("table")].find((t) => headers(t).some((h) => h.includes(word)));
  }
  function bodyRows(table) {
    const rows = table.tBodies.length ? [...table.tBodies].flatMap((b) => [...b.rows]) : [...table.rows].slice(1);
    return rows.filter((r) => r.cells.length > 1);
  }
  function cellsExpanded(row) {
    const out = [];
    for (const c of row.cells) for (let k = 0; k < (c.colSpan || 1); k++) out.push((c.innerText || "").trim());
    return out;
  }

  // 앞서 보낸 기록을 합칠 수 있는 시간(서버 세션 30분). 지나면 서버가 merged=false 로 알려 준다.
  const SENT_VALID_MS = 30 * 60 * 1000;
  const PAGES = {
    grades: { url: "https://portal.khu.ac.kr/haksa/clss/scre/allScre/index.do", name: "전체 성적" },
    current: { url: "https://portal.khu.ac.kr/haksa/clss/clss/atnlReqsDtls/index.do", name: "이번 학기 수강 과목" },
  };

  /** 화면 가운데 선택 창. options: [{label, value, primary?}] → 고른 value, 취소하면 null */
  function choose(title, desc, options) {
    return new Promise((resolve) => {
      const back = document.createElement("div");
      Object.assign(back.style, {
        position: "fixed", inset: "0", zIndex: 2147483647, background: "rgba(20,15,18,.45)",
        display: "grid", placeItems: "center", fontFamily: "'Noto Sans KR','Malgun Gothic',sans-serif",
      });
      const box = document.createElement("div");
      Object.assign(box.style, {
        background: "#fff", borderRadius: "20px", padding: "28px", width: "340px", boxShadow: "0 24px 60px rgba(0,0,0,.22)",
        textAlign: "center", color: "#1d1f23",
      });
      const t = document.createElement("div");
      t.textContent = title;
      Object.assign(t.style, { fontSize: "18px", fontWeight: "700", marginBottom: "6px" });
      const d = document.createElement("div");
      d.textContent = desc;
      Object.assign(d.style, { fontSize: "13px", color: "#6b7078", marginBottom: "18px", lineHeight: "1.5" });
      box.append(t, d);
      const pick = (v) => { back.remove(); resolve(v); };
      for (const o of options) {
        const b = document.createElement("button");
        b.textContent = o.label;
        Object.assign(b.style, {
          display: "block", width: "100%", margin: "0 0 8px", padding: "12px", borderRadius: "12px",
          border: "1.2px solid #9d1b20", background: o.primary ? "#9d1b20" : "#fff", color: o.primary ? "#fff" : "#9d1b20",
          fontSize: "15px", fontWeight: "700", cursor: "pointer",
        });
        b.onclick = () => pick(o.value);
        box.appendChild(b);
      }
      const cancel = document.createElement("button");
      cancel.textContent = "취소";
      Object.assign(cancel.style, { marginTop: "4px", border: "0", background: "none", color: "#6b7078", cursor: "pointer" });
      cancel.onclick = () => pick(null);
      box.appendChild(cancel);
      back.appendChild(box);
      document.body.appendChild(back);
    });
  }

  async function getStudent() {
    const { student: saved } = await chrome.storage.local.get("student");
    const m = (document.body.innerText || "").match(/(20\d{7,8})\s*\(\s*(재학|휴학|졸업|수료)/);
    const student = { ...(saved || {}), ...(m ? { student_id: m[1] } : {}) };
    if (!student.student_id) {
      throw new Error("학번을 아직 몰라요. 포털 첫 화면(사진 아래 학번이 보이는 곳)을 한 번 연 뒤 다시 눌러 주세요.");
    }
    const school = Object.keys(MAJORS_BY_SCHOOL).find((k) => (student.department || "").includes(k));
    if (school && !student.major) {
      const major = await choose("학과를 골라 주세요", "포털에는 학부까지만 나와요. 졸업요건은 학과 기준이에요.",
        MAJORS_BY_SCHOOL[school].map((m) => ({ label: m, value: m })));
      if (!major) return null;
      student.major = major;
      await chrome.storage.local.set({ student });
    }
    return student;
  }

  /** 지금까지 모은 성적·수강 과목을 챗봇 서버로 보낸다. kind: "grades" | "current" */
  async function saveAndSend(kind, records, setStatus) {
    const next = kind === "grades" ? "current" : "grades";
    // 다른 쪽 내용은 바로 앞 화면에서 "이어서 가져오기"로 넘어온 경우(10분 안)에만 합친다.
    // 그 밖에는 예전에 가져와 남아 있던 것이라 지운다(브라우저를 닫기 전까지 남아 있어서 섞이던 문제).
    const { chain } = await chrome.storage.session.get("chain");
    const chained = chain && chain.from === next && Date.now() - chain.at < 10 * 60 * 1000;
    if (!chained) await chrome.storage.session.remove(next);
    await chrome.storage.session.set({ [kind]: records });
    const student = await getStudent();
    if (!student) return null;
    const { grades = [], current = [], sent } = await chrome.storage.session.get(["grades", "current", "sent"]);
    // 다른 쪽을 이미 챗봇에 보냈으면(서버 세션 유효 시간 안) 묻지 않고 그 세션에 합쳐 보낸다.
    const sentOk = sent && sent.student_id === student.student_id && Date.now() - sent.at < SENT_VALID_MS;
    const alreadySent = sentOk && sent[next] > 0;
    // 다른 쪽을 아직 안 가져왔으면 이어서 가져올지 묻는다. 가져온다면 그 화면으로 넘어가서 자동으로 읽고 함께 보낸다.
    if (!alreadySent && !(next === "current" ? current : grades).length) {
      const answer = await choose(
        `${PAGES[next].name}도 가져올까요?`,
        `${PAGES[kind].name} ${records.length}과목을 읽었어요. ${PAGES[next].name}까지 가져오면 졸업요건을 더 정확히 계산할 수 있어요.`,
        [
          { label: "네, 이어서 가져올게요", value: "next", primary: true },
          { label: "아니요, 바로 챗봇으로 갈게요", value: "send" },
        ],
      );
      if (!answer) return null;
      if (answer === "next") {
        await chrome.storage.session.set({ autoRun: next, chain: { from: kind, at: Date.now() } });
        setStatus(`${PAGES[next].name} 화면으로 이동 중…`);
        goTo(PAGES[next].url);
        return { navigating: true };
      }
    }
    setStatus(alreadySent ? "앞서 보낸 성적과 합치는 중…" : "챗봇으로 보내는 중…");
    const payload = { student, records: [...grades, ...current] };
    if (sentOk) payload.merge_token = sent.token;
    const res = await chrome.runtime.sendMessage({ type: "import", payload });
    if (!res?.ok) throw new Error(res?.error || "챗봇 서버에 보내지 못했어요.");
    const merged = !!res.report.merged;
    // 서버 세션에 실제로 들어 있는 종류별 과목 수(합쳐졌으면 앞서 보낸 쪽도 유지)
    const counts = {
      grades: grades.length || (merged && sent ? sent.grades : 0),
      current: current.length || (merged && sent ? sent.current : 0),
    };
    // 서버로 넘어갔으니 성적 내용은 브라우저에 남기지 않는다(공용 컴퓨터 대비).
    // 대신 "이미 보냈다"는 표시(세션 열쇠·과목 수)만 브라우저 메모리에 둬서, 나중에 다른 쪽을 보낼 때 합친다.
    await chrome.storage.session.remove(["autoRun", "chain", "grades", "current"]);
    await chrome.storage.session.set({ sent: { token: res.report.token, student_id: student.student_id, at: Date.now(), ...counts } });
    // 팝업 안내판에 ✓ 를 붙이려고 과목 "개수"와 시각만 기억한다(성적 내용은 남기지 않음)
    await chrome.storage.local.set({ lastImport: { student_id: student.student_id, at: Date.now(), ...counts } });
    const hint = alreadySent && !merged
      ? `앞서 보낸 ${PAGES[next].name}은 챗봇에서 시간이 지나 사라졌어요. 이번 것만 보냈으니 ${PAGES[next].name}도 다시 가져와 주세요.` : "";
    return { report: res.report, merged, hint };
  }

  /** 포털은 화면이 iframe 안에 있을 수 있어서 바깥 창 주소를 바꾼다. */
  function goTo(url) {
    try { window.top.location.href = url; } catch (_) { location.href = url; }
  }

  function makeButton(label, onClick) {
    const btn = document.createElement("button");
    const face = document.createElement("img");
    face.src = chrome.runtime.getURL("kuong-face.png");
    face.alt = "";
    Object.assign(face.style, { width: "26px", height: "26px", flexShrink: "0" });
    const text = document.createElement("span");
    text.textContent = label;
    btn.append(face, text);
    Object.assign(btn.style, {
      display: "flex", alignItems: "center", gap: "8px",
      position: "fixed", right: "24px", bottom: "24px", zIndex: 2147483646, padding: "8px 18px 8px 10px",
      borderRadius: "999px", border: "0", background: "#9d1b20", color: "#fff", fontSize: "14px",
      fontWeight: "700", boxShadow: "0 8px 20px rgba(153,26,31,.3)", cursor: "pointer",
      fontFamily: "'Noto Sans KR','Malgun Gothic',sans-serif",
    });
    const setStatus = (t) => { text.textContent = t; };
    btn.addEventListener("click", async () => {
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        const out = await onClick(setStatus);
        if (!out) { setStatus(label); return; }
        if (out.navigating) return;
        const r = out.report;
        const parts = [`${r.imported}과목`];
        if (r.current) parts.push(`그중 수강 중 ${r.current}`);
        if (r.missing_count) parts.push(`DB에 없는 강좌 ${r.missing_count}개 제외`);
        setStatus(`✓ ${out.merged ? "합쳐서 보냄" : "보냄"} (${out.merged ? "총 " : ""}${parts.join(", ")})`);
        if (out.hint) setTimeout(() => alert(`쿠옹이 성적 가져오기

${out.hint}`), 300);
      } catch (e) {
        alert(`쿠옹이 성적 가져오기\n\n${e.message}`);
        setStatus(label);
      } finally {
        btn.disabled = false;
      }
    });
    return btn;
  }

  /** 표가 보이면 버튼을 붙인다. 앞 화면에서 "이어서 가져오기"를 골랐다면(autoRun) 버튼을 자동으로 누른다. */
  function mountWhen(word, btn, kind, extraCheck) {
    let tries = 0;
    const ready = () => !!findTable(word) || (extraCheck ? extraCheck() : false);
    const mount = async () => {
      if (btn.isConnected || !ready()) {
        if (!btn.isConnected && ++tries < 20) setTimeout(mount, 1000);
        return;
      }
      document.body.appendChild(btn);
      const { autoRun } = await chrome.storage.session.get("autoRun");
      if (autoRun === kind) {
        await chrome.storage.session.remove("autoRun");
        setTimeout(() => btn.click(), 600);
      }
    };
    mount();
  }

  window.KUONG = { norm, sleep, headers, findTable, bodyRows, cellsExpanded, saveAndSend, makeButton, mountWhen };
})();
