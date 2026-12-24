// brand.mjs IN.exe ICON.ico VERSION OUT.exe: Colleo's icon and name in the program (see stage_app.py).
import { readFileSync, writeFileSync } from "node:fs";
import { NtExecutable, NtExecutableResource, Data, Resource } from "resedit";

const [, , from, icon, version, to] = process.argv;
const exe = NtExecutable.from(readFileSync(from), { ignoreCert: true });
const res = NtExecutableResource.from(exe);
const groups = Resource.IconGroupEntry.fromEntries(res.entries);
const icons = Data.IconFile.from(readFileSync(icon)).icons.map((i) => i.data);
for (const g of groups) Resource.IconGroupEntry.replaceIconsForResource(res.entries, g.id, g.lang, icons);
const [info] = Resource.VersionInfo.fromEntries(res.entries);
const [major, minor, patch] = version.split(".").map(Number);
info.setFileVersion(major, minor, patch, 0, 1033);
info.setProductVersion(major, minor, patch, 0, 1033);
info.setStringValues({ lang: 1033, codepage: 1200 }, {
  FileDescription: "Colleo", ProductName: "Colleo", CompanyName: "Colleo contributors", InternalName: "Colleo",
  OriginalFilename: "Colleo.exe", LegalCopyright: "MIT License",
});
info.outputToResourceEntries(res.entries);
res.outputResource(exe);
writeFileSync(to, Buffer.from(exe.generate()));
