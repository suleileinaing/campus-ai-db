// 포털 '전체 성적 조회'(allScre) 화면: 학년도/학기 링크를 차례로 눌러 아래 상세 표를 읽는다.
// 상세 표 머리글: 강좌코드 · 과목명 · 이수구분(번호·이름 두 칸) · 학점 · 평점 · 등급 · … · 성적폐기사유 …
// 머리글 글자로 열을 찾으므로 열 순서가 바뀌어도 동작한다.
(function () {
  if (window.__kuongGrades) return;
  window.__kuongGrades = true;
  const K = window.KUONG;

  function parseDetail(table, term) {
    const h = K.headers(table);
    const idx = (w) => h.findIndex((x) => x.includes(w));
    const catIdx = h.reduce((a, x, i) => (x.includes("이수구분") ? [...a, i] : a), []);
    const recs = [];
    for (const row of K.bodyRows(table)) {
      const c = K.cellsExpanded(row);
      const code = c[idx("강좌코드")] || "";
      if (!/^[A-Z]{2,6}\d/.test(code)) continue;
      const catCell = catIdx.map((i) => c[i] || "").join(" ");
      recs.push({
        term,
        code,
        name: c[idx("과목명")] || "",
        category_code: (catCell.match(/\b(\d{2})\b/) || [])[1] || "",
        credits: c[idx("학점")] || "",
        grade: (c[idx("등급")] || "").replace(/^-$/, ""),
        discard: (c[idx("성적폐기")] || "").replace(/^-$/, ""),
      });
    }
    return recs;
  }

  async function waitForChange(prev, ms = 10000) {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      const t = K.findTable("강좌코드");
      const sig = t ? K.norm(t.innerText) : "";
      if (t && sig && sig !== prev) return t;
      await K.sleep(250);
    }
    return null;
  }

  async function collect(setStatus) {
    const summary = K.findTable("학년도/학기");
    if (!summary) throw new Error("학기 목록 표를 찾지 못했어요. 전체 성적 조회 화면인지 확인해 주세요.");
    const links = K.bodyRows(summary).map((r) => r.querySelector("a")).filter((a) => a && /20\d{2}/.test(a.innerText));
    if (!links.length) throw new Error("학년도/학기 링크를 찾지 못했어요.");
    const all = [];
    let prev = (() => { const t = K.findTable("강좌코드"); return t ? K.norm(t.innerText) : ""; })();
    for (let i = 0; i < links.length; i++) {
      const term = links[i].innerText.trim();
      setStatus(`${term} 읽는 중… (${i + 1}/${links.length})`);
      links[i].click();
      let table = await waitForChange(prev);
      if (!table && i === 0) table = K.findTable("강좌코드"); // 처음부터 그 학기가 열려 있던 경우
      if (!table) throw new Error(`${term} 상세 표가 열리지 않았어요.`);
      prev = K.norm(table.innerText);
      all.push(...parseDetail(table, term));
    }
    return all;
  }

  const label = "쿠옹이로 내 성적 가져오기";
  const btn = K.makeButton(label, async (setStatus) => K.saveAndSend("grades", await collect(setStatus), setStatus));
  K.mountWhen("학년도/학기", btn, "grades");
})();
