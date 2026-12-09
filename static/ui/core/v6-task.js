/* GUI v6 task domain adapter. */
export { TASK_ENDPOINTS, TASK_LABELS, pollTaskWatch, runTask, startTaskWatch, stopTaskWatch, syncTaskChip, taskChip, taskLabel, taskTimer, waitForTask } from "./tasks.js";
export const V6_TASK_DOMAIN = Object.freeze({ name: "task", status: "adapter", source: "tasks.js" });
