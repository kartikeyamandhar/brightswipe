export default function ({ parentElement, setTriggerValue }) {
  const params = new URLSearchParams(window.location.hash.slice(1));
  const access = params.get("access_token");
  const refresh = params.get("refresh_token");
  if (access && refresh) {
    history.replaceState(null, "", window.location.pathname + window.location.search);
    setTriggerValue("session", { access_token: access, refresh_token: refresh });
  }
}
