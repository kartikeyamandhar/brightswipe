// Keeps the sign-in for this browser, and picks up the sign-in link's result from the URL.
// The cookies are first-party, SameSite=Strict, and cleared on sign out.
const write = (name, value, seconds) => {
  const secure = location.protocol === "https:" ? "; Secure" : "";
  document.cookie = `${name}=${value}; Path=/; Max-Age=${seconds}; SameSite=Strict${secure}`;
};

// Streamlit keeps the scroll position between screens, so a new screen would open halfway down.
let view = null;

export default function ({ data, setTriggerValue }) {
  if (view !== null && view !== data.view) {
    document.querySelector('[data-testid="stMain"]')?.scrollTo(0, 0);
  }
  view = data.view;
  const params = new URLSearchParams(window.location.hash.slice(1));
  const access = params.get("access_token");
  const refresh = params.get("refresh_token");
  const failed = params.get("error_code") || params.get("error");
  if ((access && refresh) || failed) {
    history.replaceState(null, "", window.location.pathname + window.location.search);
    setTriggerValue("session", failed ? { error: failed } : { access_token: access, refresh_token: refresh });
    return;
  }
  if (data?.ref) {
    write("bs_ref", encodeURIComponent(data.ref), 60 * 60 * 24 * 30);
  }
  if (data?.op === "keep") {
    write("bs_access", encodeURIComponent(data.access), 3600);
    write("bs_refresh", encodeURIComponent(data.refresh), 60 * 60 * 24 * 30);
  } else if (data?.op === "clear") {
    write("bs_access", "", 0);
    write("bs_refresh", "", 0);
  }
}
