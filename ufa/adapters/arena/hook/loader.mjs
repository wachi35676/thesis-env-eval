// Module resolution hook for the Arena UFA adapter (registered by arena_hook.mjs).
//
// It changes NO game file. It only tells Node how to resolve two things the game
// normally gets from Vite and the browser:
//   * '@shared/...'  -> <work copy>/shared/...   (the Vite alias in vite.config.js)
//   * './input.js' imported by client/src/localPlayer.js -> input_stub.mjs, a
//     programmable stand-in for the keyboard/mouse module, so the SHIPPED client
//     movement and weapon code (localPlayer.js) runs unchanged in Node and is
//     driven by the canonical action instead of a browser.
import { pathToFileURL } from 'node:url';
import path from 'node:path';

let WORK = null;
const STUB = new URL('./input_stub.mjs', import.meta.url).href;

export async function initialize(data) {
  WORK = data.work;
}

export async function resolve(specifier, context, nextResolve) {
  if (specifier.startsWith('@shared/')) {
    const file = path.join(WORK, 'shared', specifier.slice('@shared/'.length));
    return { url: pathToFileURL(file).href, shortCircuit: true };
  }
  if (specifier === './input.js' && context.parentURL
      && context.parentURL.replace(/\\/g, '/').endsWith('/client/src/localPlayer.js')) {
    return { url: STUB, shortCircuit: true };
  }
  return nextResolve(specifier, context);
}
