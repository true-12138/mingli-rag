// 表单里的日期/时间字符串 → 后端要的整数。两个排盘面板共用。

export interface Ymd {
  year: number;
  month: number;
  day: number;
}

/** "1995-08-20" → {year, month, day}；格式不对返回 null。 */
export function splitDate(value: string): Ymd | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) return null;
  return { year, month, day };
}

/** {1995, 8, 20} → "1995-08-20"；用于从会话存档回填表单。 */
export function joinDate(year: number, month: number, day: number): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${String(year).padStart(4, "0")}-${pad(month)}-${pad(day)}`;
}

/** {13, 5} → "13:05"；用于从会话存档回填表单。 */
export function joinTime(hour: number, minute: number): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${pad(hour)}:${pad(minute)}`;
}

/** "14:30" → {hour, minute}；空值按 12:00 算，不给时辰时至少日柱是准的。 */
export function splitTime(value: string): { hour: number; minute: number } {
  const match = /^(\d{1,2}):(\d{2})$/.exec(value.trim());
  if (!match) return { hour: 12, minute: 0 };
  const hour = Math.min(23, Math.max(0, Number(match[1])));
  const minute = Math.min(59, Math.max(0, Number(match[2])));
  return { hour, minute };
}
