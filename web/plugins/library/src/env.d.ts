// Vite's ?url import of the zxing wasm (the plugin doesn't pull in vite/client).
declare module "*.wasm?url" {
  const url: string;
  export default url;
}
