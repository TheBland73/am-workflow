/// <reference types="vite/client" />

/* 构建期注入（见 vite.config.ts 的 define）：版本号与构建时刻都从这里来，
   界面不再各自手写一份。 */
declare const __APP_VERSION__: string;
declare const __APP_BUILT_AT__: string;
