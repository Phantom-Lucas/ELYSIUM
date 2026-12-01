export type Notice = (message: string) => void;
export const ownershipNames = {
  owned: "已拥有",
  not_owned: "未拥有",
  unknown: "拥有状态未知",
};
export const errorText = (error: unknown) =>
  error instanceof Error ? error.message : "操作未完成，请重试";
