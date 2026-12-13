/** The title of the page, as it is in the browser tab. */

export const APP_TITLE = "港区电动集卡任务派发与协同充电调度";

export function titleOf(page: string): string {
  return `${page} · ${APP_TITLE}`;
}
