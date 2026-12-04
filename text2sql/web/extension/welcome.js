// 사용 방법 페이지의 버튼(확장 프로그램 페이지는 인라인 스크립트를 쓸 수 없어 따로 둔다)
const on = (id, fn) => { const el = document.getElementById(id); if (el) el.onclick = fn; };
on("open-portal", () => openTab(PORTAL.home));
on("open-portal-2", () => openTab(PORTAL.home));
on("open-grades", () => openTab(PORTAL.grades));
on("open-courses", () => openTab(PORTAL.courses));
on("open-chat", async () => openTab(`${await getServer()}/#chat`));
