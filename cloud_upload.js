export default function ({ data, parentElement, setTriggerValue }) {
  const input = parentElement.querySelector("input");
  const status = parentElement.querySelector("[role=status]");
  input.disabled = data.remaining < 1;
  const selectFile = async () => {
    const file = input.files[0];
    if (!file) return;
    if (!/\.(pdf|docx|txt)$/i.test(file.name) || !file.size || file.size > data.maxBytes) {
      status.textContent = "Choose a non-empty PDF, DOCX, or TXT file within the size limit.";
      input.value = "";
      return;
    }
    input.disabled = true;
    status.textContent = "Adding résumé…";
    try {
      const content = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result.split(",", 2)[1]);
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      input.value = "";
      setTriggerValue("file", { name: file.name, content });
    } catch {
      status.textContent = "Could not read this file. Select it again to retry.";
      input.value = "";
      input.disabled = false;
    }
  };
  input.addEventListener("change", selectFile);
  return () => input.removeEventListener("change", selectFile);
}
