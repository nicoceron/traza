import { labels } from "../workflows";

export function WorkField({ label, value, onChange, type = "text", required = false, multiline = false, maxLength }: { label: string; value: string | null; onChange: (value: string) => void; type?: string; required?: boolean; multiline?: boolean; maxLength?: number }) {
  return <label className={multiline ? "work-field work-wide" : "work-field"}>{label}{multiline ? <textarea value={value ?? ""} maxLength={maxLength ?? 4000} rows={3} required={required} onChange={e => onChange(e.target.value)} /> : <input type={type} value={value ?? ""} required={required} maxLength={maxLength ?? 1000} onChange={e => onChange(e.target.value)} />}</label>;
}
export function WorkSelect({ label, value, options, onChange }: { label: string; value: string; options: readonly string[]; onChange: (value: string) => void }) {
  return <label className="work-field">{label}<select value={value} onChange={e => onChange(e.target.value)}>{options.map(option => <option key={option} value={option}>{labels[option] ?? option}</option>)}</select></label>;
}
