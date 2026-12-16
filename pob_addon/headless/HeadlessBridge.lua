-- Headless Path of Building (PoE2) + MCP Bridge
-- https://github.com/HivemindOverlord/poe2-mcp
--
-- Runs PoB's calc code with no window, so the bridge no longer depends on the
-- GUI frame loop (which stalls whenever another app, e.g. the game, has focus).
--
-- Data flow: src/pob/headless.py (ctypes on the installed PoB's lua51.dll,
-- cwd = the private working copy) -> this file -> _SimpleGraphic.def.lua stubs
-- -> real time/zlib/path functions below -> Launch.lua (loads Addons/MCPBridge,
-- whose config.lua reads its port from POB_BRIDGE_PORT) -> loop: OnFrame
-- (bridge poll + PoB recalcs) every 10 ms.
--
-- _SimpleGraphic.def.lua is NOT vendored here: headless.py copies it into the
-- working copy at run time from the PoB install or a PoB source checkout. The
-- callback table and the lcurl require hook follow upstream PoB's
-- src/HeadlessWrapper.lua (MIT).

dofile("_SimpleGraphic.def.lua")

local ffi = require("ffi")
local socket = require("socket")
local HERE = os.getenv("POB_HEADLESS_DIR") or "."
local USER = os.getenv("POB_HEADLESS_USER") or HERE

-- Real implementations of the stubs PoB actually needs
local t0 = socket.gettime()
function GetTime() return math.floor((socket.gettime() - t0) * 1000) end
function GetScriptPath() return HERE end
function GetRuntimePath() return HERE end
function GetUserPath() return USER end
function GetWorkDir() return HERE end
function MakeDir(path) os.execute('mkdir "' .. path:gsub("/", "\\") .. '" 2>nul') return true end
function GetVirtualScreenSize() return 1920, 1080 end
function ConPrintf(fmt, ...) io.stderr:write(string.format(fmt, ...), "\n") end

-- zlib via FFI on the install's zlib1.dll (PoB build codes are base64 of
-- zlib-deflated XML)
ffi.cdef[[
typedef unsigned long uLong;
int compress2(unsigned char *dest, uLong *destLen, const unsigned char *src, uLong srcLen, int level);
int uncompress(unsigned char *dest, uLong *destLen, const unsigned char *src, uLong srcLen);
uLong compressBound(uLong sourceLen);
]]
local z = ffi.load(os.getenv("POB_ZLIB") or "zlib1")
function Deflate(data)
	local bound = z.compressBound(#data)
	local out = ffi.new("unsigned char[?]", bound)
	local len = ffi.new("uLong[1]", bound)
	if z.compress2(out, len, data, #data, 9) ~= 0 then return nil, "compress failed" end
	return ffi.string(out, len[0])
end
function Inflate(data)
	local size = math.max(#data * 8, 65536)
	for _ = 1, 8 do
		local out = ffi.new("unsigned char[?]", size)
		local len = ffi.new("uLong[1]", size)
		local rc = z.uncompress(out, len, data, #data)
		if rc == 0 then return ffi.string(out, len[0]) end
		if rc ~= -5 then return nil, "uncompress failed: " .. rc end -- -5 = Z_BUF_ERROR: grow
		size = size * 4
	end
	return nil, "uncompress: output too large"
end

-- Callbacks (as upstream HeadlessWrapper.lua)
__callbackTable__ = { }
function runCallback(name, ...)
	if __callbackTable__[name] then
		return __callbackTable__[name](...)
	elseif __mainObject__ and __mainObject__[name] then
		return __mainObject__[name](__mainObject__, ...)
	end
end
local l_require = require
function require(name)
	if name == "lcurl.safe" then return end -- no network from the headless copy
	return l_require(name)
end

arg = arg or {}
dofile("Launch.lua")
__mainObject__.continuousIntegrationMode = false
-- No update checks from the headless copy
__mainObject__.CheckForUpdate = function() end
runCallback("OnInit")
runCallback("OnFrame")
if __mainObject__.promptMsg then
	io.stderr:write("[headless] startup error: ", tostring(__mainObject__.promptMsg), "\n")
	os.exit(2)
end
io.stderr:write("[headless] PoB initialised; bridge port ", tostring(MCPConfig and MCPConfig.PORT), "\n")
io.stderr:flush()

while true do
	local ok, err = pcall(runCallback, "OnFrame")
	if not ok then io.stderr:write("[headless] OnFrame error: ", tostring(err), "\n") end
	socket.sleep(0.01)
end
