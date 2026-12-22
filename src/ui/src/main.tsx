import "./styles/shell-boot.css";

void import("./workbench/mount").then(async ({ mountRunRoute }) => {
  const container = document.getElementById("root");
  if (container !== null && mountRunRoute(container)) return;
  await import("./shell-main");
});
