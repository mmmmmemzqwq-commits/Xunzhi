import {build} from 'esbuild';
import {createHash} from 'node:crypto';
import {mkdir,writeFile,readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {Internals} from 'remotion';
import {PLAYER_CLASS} from './src/layout.js';
const root=path.dirname(fileURLToPath(import.meta.url)),out=path.resolve(root,'../static');
await mkdir(out,{recursive:true});
await build({entryPoints:[path.join(root,'src/index.jsx')],outfile:path.join(out,'knowledge.bundle.js'),bundle:true,minify:true,
  format:'iife',target:['chrome120','safari16'],jsx:'automatic',define:{'process.env.NODE_ENV':'"production"'},legalComments:'eof'});
const css=Internals.CSSUtils.makeDefaultPreviewCSS('.'+PLAYER_CLASS,'#fff');
const styleHash=createHash('sha256').update(css).digest('base64');
const pkg=JSON.parse(await readFile(path.join(root,'node_modules/@remotion/player/package.json'),'utf8'));
await writeFile(path.join(out,'knowledge-csp.json'),JSON.stringify({schema_version:1,player_class:PLAYER_CLASS,remotion_version:pkg.version,style_hashes:[styleHash]},null,2)+'\n');
console.log(JSON.stringify({bundle:path.join(out,'knowledge.bundle.js'),remotion:pkg.version,styleHash}));
