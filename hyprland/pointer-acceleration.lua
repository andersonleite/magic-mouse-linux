-- Pointer acceleration for the Magic Mouse in the style of macOS, for Hyprland's
-- Lua config. Paste into ~/.config/hypr/input.lua (or require it) and put your
-- mouse's name, from `hyprctl devices`, in the list at the bottom.
--
-- A slow hand moves the pointer less, for precision when arriving on a target,
-- and a fast hand moves it more, to cross the screen in one short stroke.
--   gain(v) = slow + (fast - slow) * v^curve / (v^curve + mid^curve)
-- v is the speed of the mouse in counts per millisecond. In recorded use it
-- runs from about 0.2 (aiming) to 8 (throwing the pointer across the screen).
local accel = {
  slow = 0.5,  -- gain with the mouse almost still (lower = more precise arrival)
  fast = 2.8,  -- highest gain, for fast strokes
  mid = 3.0,   -- speed at which the gain is halfway between the two
  curve = 1.4, -- how abruptly slow turns into fast
}

local function accel_profile(c)
  local step, points = 0.5, {}
  for i = 0, 24 do
    local v = i * step
    local k = v ^ c.curve
    local gain = c.slow + (c.fast - c.slow) * k / (k + c.mid ^ c.curve)
    points[#points + 1] = string.format("%.3f", v * gain)
  end
  return "custom " .. step .. " " .. table.concat(points, " ")
end

for _, name in ipairs({ "your-magic-mouse", "apple-inc.-magic-mouse" }) do
  hl.device({ name = name, accel_profile = accel_profile(accel), natural_scroll = true })
end
