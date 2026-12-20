// Write the PNG-backed ICNS entries for standard and Retina displays.
const fs = require("node:fs");
const path = require("node:path");
const [folder, output] = process.argv.slice(2);
const sizes = { icp4: "16x16", ic11: "16x16@2x", icp5: "32x32", ic12: "32x32@2x",
  ic07: "128x128", ic13: "128x128@2x", ic08: "256x256", ic14: "256x256@2x",
  ic09: "512x512", ic10: "512x512@2x" };
function chunk(type, data) {
  const header = Buffer.alloc(8);
  header.write(type, "ascii");
  header.writeUInt32BE(data.length + header.length, 4);
  return Buffer.concat([header, data]);
}
const entries = Object.entries(sizes).map(([type, name]) => {
  const png = fs.readFileSync(path.join(folder, "icon_" + name + ".png"));
  const side = parseInt(name, 10) * (name.endsWith("@2x") ? 2 : 1);
  if (png.readUInt32BE(16) !== side || png.readUInt32BE(20) !== side) {
    throw new Error("Wrong Mac icon size: " + name);
  }
  return chunk(type, png);
});
fs.writeFileSync(output, chunk("icns", Buffer.concat(entries)));
