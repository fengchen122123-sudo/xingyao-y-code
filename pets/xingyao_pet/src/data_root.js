const path = require("path");
const fs = require("fs");
const os = require("os");

/**
 * 解析当前进程应使用的星瑶用户数据根目录：
 * 1. XINGYAOCODE_DATA_DIR / YCODE_DATA_DIR（用户显式指定）
 * 2. XINGYAOCODE_ACTIVE_DATA_DIR（由主程序 Python 选址后显式透传）
 * 3. 独立启动兜底：已存在 ~/.xingyaocode 用新目录，仅存在 ~/.ycode 用旧目录，否则默认 ~/.xingyaocode
 */
function resolveUserDataRoot(env = process.env, homeDir = os.homedir()) {
  const newExplicit = String((env && env.XINGYAOCODE_DATA_DIR) || "").trim();
  if (newExplicit) return path.resolve(newExplicit);

  const legacyExplicit = String((env && env.YCODE_DATA_DIR) || "").trim();
  if (legacyExplicit) return path.resolve(legacyExplicit);

  const activeInherited = String((env && env.XINGYAOCODE_ACTIVE_DATA_DIR) || "").trim();
  if (activeInherited) return path.resolve(activeInherited);

  const newDefault = path.join(homeDir, ".xingyaocode");
  const legacyDefault = path.join(homeDir, ".ycode");
  try {
    if (fs.existsSync(newDefault)) return newDefault;
    if (fs.existsSync(legacyDefault)) return legacyDefault;
  } catch {
    // 目录不可访问时回落默认新目录
  }
  return newDefault;
}

module.exports = { resolveUserDataRoot };
