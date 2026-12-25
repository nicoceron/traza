// Writing a question in SQL. The name of a table or of a column writes itself where the cursor
// was, Ctrl or ⌘ with Enter asks, and Enter beside the name of the question saves it.
const area = () => document.querySelector("#consulta textarea");

document.addEventListener("click", (event) => {
  const name = event.target.closest("[data-write]")?.dataset.write;
  const field = area();
  if (!name || !field) return;
  const before = field.value.slice(0, field.selectionStart);
  const glued = /[\w"')*]$/.test(before);
  field.setRangeText(glued ? ` ${name}` : name, field.selectionStart, field.selectionEnd, "end");
  field.dispatchEvent(new Event("input", { bubbles: true }));
  field.focus();
});

document.addEventListener("keydown", (event) => {
  const { key, target } = event;
  const save = target.name === "titulo" && target.closest("dialog").querySelector("[type=submit]");
  const ask = target === area() && (event.metaKey || event.ctrlKey);
  if (key !== "Enter" || !(save || ask)) return;
  event.preventDefault();
  target.form.requestSubmit(save || null);
});
