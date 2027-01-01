const assets: unknown[] = [];
export const registerAsset = (a: unknown) => assets.push(a);
export const getAssetByID = (id: number) => assets[id - 1];
