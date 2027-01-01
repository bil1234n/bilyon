/** Bundles the React Native app for the browser (react-native-web + esbuild). `node web/build.mjs [outdir] [--watch]` */
import {build, context} from 'esbuild';
import {cp, mkdir, readdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const outdir = path.resolve(args.find(a => !a.startsWith('--')) ?? path.join(root, 'web/dist'));

const options = {
  entryPoints: {app: path.join(root, 'web/index.tsx')},
  outdir,
  bundle: true,
  format: 'iife',
  platform: 'browser',
  target: ['es2020'],
  minify: !args.includes('--dev'),
  sourcemap: args.includes('--dev') ? 'inline' : false,
  jsx: 'automatic',
  loader: {'.js': 'jsx', '.ttf': 'file', '.png': 'file'},
  resolveExtensions: ['.web.tsx', '.web.ts', '.web.js', '.tsx', '.ts', '.jsx', '.mjs', '.js', '.json'],
  mainFields: ['browser', 'module', 'main'],
  conditions: ['browser', 'import', 'default'],
  alias: {
    'react-native': 'react-native-web',
    'react-native-passkey': path.join(root, 'web/shims/passkey.ts'),
    'react-native-vision-camera': path.join(root, 'web/shims/camera.tsx'),
    'react-native-image-picker': path.join(root, 'web/shims/image-picker.ts'),
    '@react-native/assets-registry/registry': path.join(root, 'web/shims/assets-registry.ts'),
    '@react-native-async-storage/async-storage': path.join(root, 'web/shims/async-storage.ts'),
  },
  define: {__DEV__: 'false', 'process.env.NODE_ENV': '"production"', 'process.env.JEST_WORKER_ID': 'undefined',
    global: 'globalThis', 'process.env.EXPO_OS': '"web"'},
  logLevel: 'info',
  metafile: args.includes('--meta'),
};

await mkdir(path.join(outdir, 'fonts'), {recursive: true});
const fonts = path.join(root, 'modules/bilyon-native/assets/fonts');
await Promise.all((await readdir(fonts)).map(f => cp(path.join(fonts, f), path.join(outdir, 'fonts', f))));
for (const page of (await readdir(path.join(root, 'web'))).filter(f => f.endsWith('.html') || f === 'duo.js')) {
  await cp(path.join(root, 'web', page), path.join(outdir, page));
}

if (args.includes('--watch')) {
  const ctx = await context(options);
  await ctx.watch();
} else {
  const r = await build(options);
  if (r.metafile) {
    const out = Object.values(r.metafile.outputs)[0];
    console.log(Object.entries(out.inputs).sort((a, b) => b[1].bytesInOutput - a[1].bytesInOutput).slice(0, 25)
      .map(([k, v]) => `${(v.bytesInOutput / 1024).toFixed(0)}KB ${k}`).join('\n'));
  }
}
