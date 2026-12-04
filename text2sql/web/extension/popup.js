// 팝업 = 단계별 안내판. 저장된 학생 정보·마지막 가져오기 기록으로 각 단계에 ✓ 를 붙이고, 다음 할 단계를 강조한다.
const $ = (id) => document.getElementById(id);
const MAJORS_BY_SCHOOL = { "컴퓨터공학부": ["컴퓨터공학과", "인공지능학과"] };

function ago(t) {
  const m = Math.round((Date.now() - t) / 60000);
  return m < 1 ? "방금" : m < 60 ? `${m}분 전` : m < 1440 ? `${Math.round(m / 60)}시간 전` : `${Math.round(m / 1440)}일 전`;
}

async function loadMajors(server, selected) {
  const sel = $("major");
  try {
    const r = await fetch(`${server}/api/conditions`);
    const { departments = [] } = await r.json();
    sel.innerHTML = `<option value="">학과를 골라 주세요</option>` +
      departments.map((d) => `<option ${d === selected ? "selected" : ""}>${d}</option>`).join("");
  } catch (_) {
    sel.innerHTML = `<option value="">학과 목록을 불러오지 못했어요(서버 확인)</option>`;
  }
}

function setStep(id, state, tag) {
  const li = $(id);
  li.classList.toggle("done", state === "done");
  li.classList.toggle("now", state === "now");
  if (tag !== undefined) $(`${id}-tag`).textContent = tag;
}

async function render() {
  const { student, lastImport } = await chrome.storage.local.get(["student", "lastImport"]);
  const sid = student?.student_id;
  // 1. 로그인(학번 인식)
  if (sid) {
    setStep("s1", "done", "✓ 완료");
    $("s1-desc").textContent = `${sid}${student.name ? ` · ${student.name}` : ""} · ${student.department || "학부 미확인"}`;
    $("open-portal").hidden = true;
  } else {
    setStep("s1", "now", "아직 안 됨");
    $("open-portal").hidden = false;
  }
  // 2. 학과: 학부(컴퓨터공학부 등)면 고르기 필수, 이미 학과면 그대로 써도 된다
  const school = Object.keys(MAJORS_BY_SCHOOL).find((k) => (student?.department || "").includes(k));
  const majorOk = !!student?.major || (sid && !school);
  setStep("s2", majorOk ? "done" : sid ? "now" : "", majorOk ? `✓ ${student?.major || (student?.department || "").split(/\s+/).pop()}` : sid ? "골라 주세요" : "");
  // 3·4. 마지막으로 보낸 기록(과목 수만 기억) + 챗봇 서버에 지금도 연동돼 있는지 확인
  const fresh = lastImport && lastImport.student_id === sid;
  let g = fresh ? lastImport.grades : 0, c = fresh ? lastImport.current : 0;
  const linked = (g || c) ? await checkLinked() : false;
  if ((g || c) && !linked) {
    // 보낸 적은 있지만 챗봇에서 사라짐(30분 지남·브라우저나 서버를 다시 켬) → 다시 가져오기를 빨간 칸으로
    setStep("s3", "now", "연동 끊김");
    $("s3-desc").textContent = "챗봇 연동이 끊겼어요(30분이 지났거나 브라우저·서버를 다시 켰어요). 성적을 다시 가져와 주세요.";
    setStep("s4", "", "선택");
    setStep("s5", "");
    return;
  }
  $("s3-desc").innerHTML = "화면이 열리면 오른쪽 아래 <b>〔쿠옹이로 내 성적 가져오기〕</b>를 눌러요.";
  setStep("s3", g ? "done" : sid && majorOk ? "now" : "", g ? `✓ ${g}과목 · ${ago(lastImport.at)}` : "");
  setStep("s4", c ? "done" : "", c ? `✓ ${c}과목 · ${ago(lastImport.at)}` : "선택");
  setStep("s5", g || c ? "now" : "");
}

/** 마지막으로 보낸 세션이 챗봇 서버에 아직 살아 있는지(토큰은 브라우저 메모리에만 있음) */
async function checkLinked() {
  const { sent } = await chrome.storage.session.get("sent");
  if (!sent?.token) return false;
  try {
    const r = await fetch(`${await getServer()}/api/me`, { headers: { Authorization: `Bearer ${sent.token}` } });
    return r.ok;
  } catch (_) {
    return false; // 서버에 연결되지 않음
  }
}

(async () => {
  const { student } = await chrome.storage.local.get("student");
  const server = await getServer();
  $("server").value = server;
  await render();
  loadMajors(server, student?.major || "");
})();

$("open-portal").onclick = () => openTab(PORTAL.home);
$("open-grades").onclick = () => openTab(PORTAL.grades);
$("open-courses").onclick = () => openTab(PORTAL.courses);
$("open-chat").onclick = async () => openTab(`${await getServer()}/#chat`, { newTab: true });
$("guide").onclick = () => openTab(chrome.runtime.getURL("welcome.html"), { newTab: true });

$("major").addEventListener("change", async () => {
  const { student = {} } = await chrome.storage.local.get("student");
  await chrome.storage.local.set({ student: { ...student, major: $("major").value } });
  render();
});
$("server").addEventListener("change", async () => {
  await chrome.storage.local.set({ server: $("server").value });
  const { student } = await chrome.storage.local.get("student");
  loadMajors($("server").value, student?.major || "");
});
$("clear").addEventListener("click", async () => {
  await chrome.storage.local.remove(["student", "lastImport"]);
  $("major").value = "";
  render();
  $("s1-desc").textContent = "지웠어요. 포털 첫 화면을 열면 다시 기억해요.";
});
