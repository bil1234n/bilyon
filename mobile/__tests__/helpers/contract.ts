/**
 * Does the server really send what the app's types promise? Reads the return types of `BilyonApi` with the TypeScript
 * compiler and compares each live answer with them, so a renamed or missing field shows up as a failing test instead of
 * a blank or a zero on somebody's screen.
 */
import path from 'node:path';
import ts from 'typescript';
import type {BilyonApi} from '../../src/api/client';

const root = path.resolve(__dirname, '../..');
let returns: Map<string, ts.Type> | null = null;
let checker: ts.TypeChecker;

function load(): Map<string, ts.Type> {
  if (returns) {
    return returns;
  }
  const cfg = ts.parseJsonConfigFileContent(ts.readConfigFile(path.join(root, 'tsconfig.json'), ts.sys.readFile).config, ts.sys, root);
  const file = path.join(root, 'src/api/client.ts');
  const program = ts.createProgram([file], {...cfg.options, types: [], noEmit: true, skipLibCheck: true});
  checker = program.getTypeChecker();
  returns = new Map();
  for (const node of program.getSourceFile(file)!.statements) {
    if (ts.isClassDeclaration(node) && node.name?.text === 'BilyonApi') {
      for (const m of node.members) {
        const sig = ts.isMethodDeclaration(m) && ts.isIdentifier(m.name) ? checker.getSignatureFromDeclaration(m) : undefined;
        const promise = sig && (checker.getReturnTypeOfSignature(sig) as ts.TypeReference);
        const t = promise && checker.getTypeArguments(promise)[0];
        if (t && sig) {
          returns.set((m.name as ts.Identifier).text, t);
        }
      }
    }
  }
  return returns;
}

function misfit(type: ts.Type, value: unknown, at: string): string[] {
  const F = ts.TypeFlags;
  const f = type.flags;
  const no = (): string[] => [`${at} should be ${checker.typeToString(type)} but is ${JSON.stringify(value)?.slice(0, 60) ?? 'missing'}`];
  if (f & (F.Any | F.Unknown | F.Void | F.TypeParameter)) {
    return [];
  }
  if (type.isUnion()) {
    const tries = type.types.map(t => misfit(t, value, at));
    if (tries.some(t => !t.length)) {
      return [];
    }
    return typeof value === 'object' && value !== null ? tries.sort((a, b) => a.length - b.length)[0]! : no();
  }
  if (type.isStringLiteral() || type.isNumberLiteral()) {
    return value === type.value ? [] : no();
  }
  if (f & F.BooleanLiteral) {
    return checker.typeToString(type) === String(value) ? [] : no();
  }
  if (f & F.Undefined) {
    return value === undefined ? [] : no();
  }
  if (f & F.Null) {
    return value === null ? [] : no();
  }
  for (const [flag, name] of [[F.String, 'string'], [F.Number, 'number'], [F.Boolean, 'boolean']] as const) {
    if (f & flag) {
      return typeof value === name ? [] : no();
    }
  }
  if (checker.isArrayType(type)) {
    const item = checker.getTypeArguments(type as ts.TypeReference)[0]!;
    return Array.isArray(value) ? value.slice(0, 3).flatMap((v, i) => misfit(item, v, `${at}[${i}]`)) : no();
  }
  if (typeof value !== 'object' || value === null) {
    return no();
  }
  return checker.getPropertiesOfType(type).flatMap(p => {
    const v = (value as Record<string, unknown>)[p.name];
    if (v === undefined && p.flags & ts.SymbolFlags.Optional) {
      return [];
    }
    return misfit(checker.getTypeOfSymbol(p), v, `${at}.${p.name}`);
  });
}

/** Every difference seen since the last `takeMisfits`. */
const seen = new Set<string>();
export const takeMisfits = (): string[] => {
  const all = [...seen];
  seen.clear();
  return all;
};

/** The same client, but every answer is compared with its type. */
export function watched(api: BilyonApi): BilyonApi {
  const types = load();
  return new Proxy(api, {
    get(target, name, self) {
      const v = Reflect.get(target, name, self) as unknown;
      const type = types.get(String(name));
      if (typeof v !== 'function' || !type || ['request', 'withStepUp'].includes(String(name))) {
        return v;
      }
      return async (...a: unknown[]) => {
        const out = await (v as (...x: unknown[]) => Promise<unknown>).apply(self, a);
        misfit(type, out, `${String(name)}()`).forEach(m => seen.add(m.replace(/\[\d\]/g, '[]')));
        return out;
      };
    },
  });
}
