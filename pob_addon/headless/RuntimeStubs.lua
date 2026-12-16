-- Headless runtime API for Path of Building (PoE2)
-- https://github.com/HivemindOverlord/poe2-mcp
--
-- The GUI host (SimpleGraphic.dll) gives PoB's Lua a set of global functions:
-- callbacks, drawing, images, text measuring, paths, modules, console. With no
-- window there is nothing to draw, so this file defines those globals as
-- harmless stand-ins. HeadlessBridge.lua loads it first, then replaces the few
-- that must really work (time, paths, zlib, MakeDir, ConPrintf).
--
-- Written for this project from the API PoB calls; replaces the earlier lookup
-- of upstream's _SimpleGraphic.def.lua, which packaged PoB releases do not ship.

local function noop() end

-- Callbacks: PoB registers OnInit/OnFrame/... here; HeadlessBridge.lua runs them.
__callbackTable__ = __callbackTable__ or {}
function SetCallback(name, func) __callbackTable__[name] = func end
function GetCallback(name) return __callbackTable__[name] end
function SetMainObject(object) __mainObject__ = object end

-- Images: loads always "succeed" with a 1x1 size; nothing is decoded.
local ImageHandle = {}
ImageHandle.__index = ImageHandle
function NewImageHandle() return setmetatable({ valid = false }, ImageHandle) end
function ImageHandle:Load() self.valid = true end
function ImageHandle:Unload() self.valid = false end
function ImageHandle:IsValid() return self.valid end
function ImageHandle:IsLoading() return false end
function ImageHandle:SetLoadingPriority() end
function ImageHandle:ImageSize() return 1, 1 end
function ImageHandle:LoadArtRectangle() end
function ImageHandle:LoadArtArcBand() end
NewArtHandle = noop
Texture = { new = noop }

-- Screen and drawing
function GetScreenSize() return 1920, 1080 end
function GetVirtualScreenSize() return 1920, 1080 end
function GetScreenScale() return 1 end
function GetDPIScaleOverridePercent() return 1 end
SetDPIScaleOverridePercent = noop
SetClearColor = noop
SetDrawLayer = noop
GetDrawLayer = function() return 0 end
SetViewport = noop
SetBlendMode = noop
SetDrawColor = noop
GetDrawColor = function() return 1, 1, 1, 1 end
DrawImage = noop
DrawImageQuad = noop
DrawString = noop
function DrawStringWidth() return 1 end
function DrawStringCursorIndex() return 0 end
function GetAsyncCount() return 0 end
RenderInit = noop

-- PoB colour codes: ^0-^9 and ^xRRGGBB
function StripEscapes(text)
	return (text:gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", ""))
end

-- Files, paths, OS (HeadlessBridge.lua overrides the path functions)
NewFileSearch = noop -- no results; PoB treats nil as "nothing found"
function GetCloudProvider() return nil, nil, nil end
function GetScriptPath() return "" end
function GetRuntimePath() return "" end
function GetUserPath() return "" end
function GetWorkDir() return "" end
SetWorkDir = noop
MakeDir = noop
RemoveDir = noop
function GetTime() return 0 end

-- Input, window, clipboard
SetWindowTitle = noop
function GetCursorPos() return 0, 0 end
SetCursorPos = noop
ShowCursor = noop
function IsKeyDown() return false end
Copy = noop
Paste = noop
SetForeground = noop

-- Compression (HeadlessBridge.lua replaces these with zlib)
function Deflate() return "" end
function Inflate() return "" end

-- Sub-scripts (background downloads in the GUI); never started headless
LaunchSubScript = noop
AbortSubScript = noop
function IsSubScriptRunning() return false end

-- Modules. PCall returns nil then the results on success, or the error
-- message on failure (the GUI host's convention).
function PCall(func, ...)
	local ret = { pcall(func, ...) }
	if ret[1] then
		return nil, unpack(ret, 2, table.maxn(ret))
	end
	return ret[2]
end

local function lua_name(name)
	return name:match("%.lua$") and name or (name .. ".lua")
end

function LoadModule(name, ...)
	local func, err = loadfile(lua_name(name))
	if not func then
		error("LoadModule() error loading '" .. lua_name(name) .. "': " .. err)
	end
	return func(...)
end

function PLoadModule(name, ...)
	local func, err = loadfile(lua_name(name))
	if not func then
		error("PLoadModule() error loading '" .. lua_name(name) .. "': " .. err)
	end
	return PCall(func, ...)
end

-- Console and process control
function ConPrintf(fmt, ...) print(string.format(fmt, ...)) end
ConPrintTable = noop
ConExecute = noop
ConClear = noop
SpawnProcess = noop
OpenURL = noop
SetProfiling = noop
TakeScreenshot = noop
Restart = noop
Exit = noop
