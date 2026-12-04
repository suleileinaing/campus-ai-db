// 포털 '수강신청 내역'(atnlReqsDtls) 화면: 이번 학기에 듣고 있는 과목을 읽는다(성적 없음 → 서버에서 '수강중').
// 표 머리글: 이수구분 · 학수번호분반(CSE406-07) · 교과목명 · 학점 · 수강철회여부 · 담당교수 …
// 실제 화면 구조가 조금 달라도 읽히도록:
//  - 머리글 이름 대신 "CSE406-07" 모양 글자가 있는 행을 찾는다(칸 안에 다른 글자가 같이 있어도 됨)
//  - 이수구분처럼 위아래로 합쳐진 칸(rowspan)은 윗줄 값을 이어 쓴다
//  - 표(table)가 아니면 화면 글자를 줄 단위로 읽는다
(function () {
  if (window.__kuongCourses) return;
  window.__kuongCourses = true;
  const K = window.KUONG;
  const CODE_RE = /([A-Z]{2,6}\d+[A-Z]?\d*)\s*-\s*([A-Z0-9]{2,3})(?![A-Z0-9])/;
  const CATEGORY_RE = /(전공|교양|배분|중핵|필수|선택|기초|자유|교직|일반|이수)/;

  function pageTerm() {
    // 학기 선택 칸이나 제목에 "2026학년도 2학기"처럼 나오면 그 학기, 없으면 서버가 현재 학기로 채운다
    const sel = [...document.querySelectorAll("select")].map((s) => s.options[s.selectedIndex]?.text || "").join(" ");
    const m = `${sel} ${document.body.innerText || ""}`.match(/(20\d{2})\s*학년도\s*(1|2|여름|겨울)\s*학기/);
    return m ? `${m[1]}/${m[2]}학기` : "";
  }

  /** 과목 코드가 든 행이 가장 많은 표. 같으면 안쪽(뒤에 나오는) 표. */
  function courseTable() {
    let best = null, bestN = 0;
    for (const t of document.querySelectorAll("table")) {
      const n = [...t.rows].filter((r) => r.cells.length > 1 && CODE_RE.test(r.innerText || "")).length;
      if (n && n >= bestN) { best = t; bestN = n; }
    }
    return best;
  }

  function fromTable(table, term) {
    const h = K.headers(table);
    const col = (...words) => h.findIndex((x) => words.some((w) => x.includes(w)));
    const iCat = col("이수구분"), iName = col("교과목명", "과목명"), iCred = col("학점"), iWd = col("철회");
    const recs = [];
    let prev = [];
    for (const row of [...table.rows]) {
      if (row.cells.length < 2 || !CODE_RE.test(row.innerText || "")) continue;
      let c = K.cellsExpanded(row);
      // 앞쪽 칸이 윗줄과 합쳐져 빠졌으면 윗줄 값으로 채워 열 위치를 맞춘다
      if (h.length && c.length < h.length) c = [...prev.slice(0, h.length - c.length), ...c];
      prev = c;
      const ci = c.findIndex((x) => CODE_RE.test(x));
      if (ci < 0) continue;
      const m = c[ci].match(CODE_RE);
      const aligned = h.length === c.length;
      const after = c.slice(ci + 1);
      const name = (aligned && iName >= 0 && c[iName]) || after.find((x) => /[가-힣A-Za-z]{2,}/.test(x) && !CATEGORY_RE.test(x)) || "";
      const cat = (aligned && iCat >= 0 && c[iCat]) || c.find((x, i) => i !== ci && x.length <= 10 && CATEGORY_RE.test(x)) || "";
      const cred = (aligned && iCred >= 0 && c[iCred]) || after.find((x) => /^\d(\.\d)?$/.test(x)) || "";
      recs.push({
        term,
        code: `${m[1]}-${m[2]}`,
        name: name.trim(),
        category_name: cat.replace(/\s+/g, ""),
        credits: cred,
        withdrawn: aligned && iWd >= 0 ? c[iWd] : "",
        current: true,
      });
    }
    return recs;
  }

  /** 표가 아닌 화면(그리드 등): 글자를 줄 단위로 보고 코드가 있는 줄만 읽는다. */
  function fromText(term) {
    const recs = [];
    for (const line of (document.body.innerText || "").split("\n")) {
      const m = line.match(CODE_RE);
      if (!m) continue;
      const rest = line.slice(m.index + m[0].length).split("\t").map((s) => s.trim()).filter(Boolean);
      recs.push({ term, code: `${m[1]}-${m[2]}`, name: rest[0] || "", current: true });
    }
    return recs;
  }

  function collect() {
    const term = pageTerm();
    const table = courseTable();
    let recs = table ? fromTable(table, term) : [];
    if (!recs.length) recs = fromText(term);
    // 같은 과목이 두 번 잡히면 하나만
    const seen = new Set();
    recs = recs.filter((r) => !seen.has(r.code) && seen.add(r.code));
    if (!recs.length) {
      const heads = [...document.querySelectorAll("table")].map((t) => K.headers(t).filter(Boolean).slice(0, 6).join("·")).filter(Boolean);
      throw new Error(
        "읽을 수강 과목이 없어요.\n\n" +
        `[확인용] 이 화면의 표 ${heads.length}개: ${heads.slice(0, 5).join(" / ") || "없음"}\n` +
        "이 내용을 캡처해서 알려 주세요.",
      );
    }
    return recs;
  }

  const label = "쿠옹이로 이번 학기 과목 가져오기";
  const btn = K.makeButton(label, async (setStatus) => {
    setStatus("수강 과목 읽는 중…");
    return K.saveAndSend("current", collect(), setStatus);
  });
  // 표 머리글이 달라도 버튼이 보이도록, 과목 코드가 보이면 붙인다
  K.mountWhen("학수번호", btn, "current", () => !!courseTable() || CODE_RE.test(document.body.innerText || ""));
})();
