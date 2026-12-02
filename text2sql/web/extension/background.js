// 챗봇 서버로 보내는 일은 여기서 한다(확장 프로그램 권한으로 보내야 포털 페이지의 보안 제한을 받지 않는다).
const DEFAULT_SERVER = "https://campus-ai.apps.khu-return.com";

// 포털 화면의 스크립트가 임시 저장소(브라우저를 닫으면 사라짐)를 쓸 수 있게 한다.
chrome.storage.session.setAccessLevel({ accessLevel: "TRUSTED_AND_UNTRUSTED_CONTEXTS" });

// 처음 설치했을 때 한 번만 사용 방법 페이지를 연다
chrome.runtime.onInstalled.addListener(({ reason }) => {
  if (reason === "install") chrome.tabs.create({ url: chrome.runtime.getURL("welcome.html") });
});

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg?.type !== "import") return;
  (async () => {
    const { server = DEFAULT_SERVER } = await chrome.storage.local.get("server");
    try {
      const r = await fetch(`${server}/api/import`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(msg.payload),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) return reply({ ok: false, error: data.error || `서버 오류 (${r.status})` });
      // 토큰은 주소의 # 뒤에 붙여 넘긴다(# 뒤는 서버 로그에 남지 않는다). 챗봇 화면이 읽고 바로 지운다.
      await chrome.tabs.create({ url: `${server}/#import=${encodeURIComponent(data.token)}` });
      reply({ ok: true, report: data });
    } catch (e) {
      reply({ ok: false, error: `챗봇 서버에 연결하지 못했어요 (${server}).` });
    }
  })();
  return true; // 비동기 응답
});
