// 팝업·환영 페이지가 함께 쓰는 주소
const DEFAULT_SERVER = "https://campus-ai.apps.khu-return.com";
const PORTAL = {
  home: "https://portal.khu.ac.kr/",
  grades: "https://portal.khu.ac.kr/haksa/clss/scre/allScre/index.do",
  courses: "https://portal.khu.ac.kr/haksa/clss/clss/atnlReqsDtls/index.do",
};
// 팝업: 새 탭을 만들지 않고 지금 보고 있는 탭에서 그 화면으로 이동한 뒤 팝업을 닫는다.
// 사용 방법 페이지, 그리고 챗봇(newTab): 새 탭으로 연다.
const openTab = async (url, { newTab = false } = {}) => {
  const inPopup = !!document.body.dataset.popup && !newTab;
  const [tab] = inPopup ? await chrome.tabs.query({ active: true, currentWindow: true }) : [];
  if (tab?.id != null) await chrome.tabs.update(tab.id, { url });
  else await chrome.tabs.create({ url });
  if (document.body.dataset.popup) window.close();
};
const getServer = async () => (await chrome.storage.local.get("server")).server || DEFAULT_SERVER;
