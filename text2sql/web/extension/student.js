// 포털 화면 어디서든 "학번 ( 재학 )" 줄을 찾아 이름·학번·학과를 기억한다(본인 브라우저 안에만 저장).
// 예) 이름
//     2023123456 ( 재학 )
//     소프트웨어융합대학 컴퓨터공학부
(function () {
  function capture() {
    const lines = (document.body?.innerText || "").split("\n").map((l) => l.trim()).filter(Boolean);
    for (let i = 0; i < lines.length; i++) {
      const m = lines[i].match(/^(20\d{7,8})\s*\(\s*(재학|휴학|졸업|수료|졸업유예)\s*\)$/);
      if (!m) continue;
      const student = {
        student_id: m[1],
        status: m[2],
        name: i > 0 && lines[i - 1].length <= 20 ? lines[i - 1] : "",
        department: lines[i + 1] && /(대학|학부|학과|전공)/.test(lines[i + 1]) ? lines[i + 1] : "",
        saved_at: Date.now(),
      };
      // 팝업에서 고른 학과(major)는 첫 화면에 안 나오므로 지우지 않고 그대로 둔다
      chrome.storage.local.get("student").then(({ student: prev }) => {
        const same = prev && prev.student_id === student.student_id;
        chrome.storage.local.set({ student: { ...student, major: same ? prev.major || "" : "" } });
      });
      return true;
    }
    return false;
  }
  if (!capture()) setTimeout(capture, 2000); // 화면이 늦게 그려지는 경우 한 번 더
})();
