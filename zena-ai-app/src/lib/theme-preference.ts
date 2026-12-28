export type ThemePreference = "light" | "dark" | "auto";

const SHARED_THEME_KEY = "user_theme";
const ZENA_THEME_KEY = "zena-theme";

function isThemePreference(value: string | null): value is ThemePreference {
  return value === "light" || value === "dark" || value === "auto";
}

function readThemeCookie(): ThemePreference | null {
  const cookies = document.cookie.split(";");
  for (const cookie of cookies) {
    const [name, ...parts] = cookie.trim().split("=");
    if (name === SHARED_THEME_KEY || name === "theme") {
      const value = decodeURIComponent(parts.join("="));
      if (isThemePreference(value)) return value;
    }
  }
  return null;
}

export function readSharedThemePreference(): ThemePreference {
  try {
    const storedTheme = localStorage.getItem(SHARED_THEME_KEY);
    if (isThemePreference(storedTheme)) return storedTheme;
  } catch (error) {
    console.error("Could not read the saved Zenalyze theme preference.", error);
  }
  return readThemeCookie() ?? "light";
}

function getEffectiveTheme(preference: ThemePreference): "light" | "dark" {
  if (preference !== "auto") return preference;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function initializeZenaTheme() {
  const preference = readSharedThemePreference();
  const effectiveTheme = getEffectiveTheme(preference);
  document.documentElement.classList.toggle("dark", effectiveTheme === "dark");
  document.documentElement.style.colorScheme = effectiveTheme;

  try {
    localStorage.setItem(ZENA_THEME_KEY, preference === "auto" ? "system" : preference);
  } catch (error) {
    console.error("Could not initialize the Zena AI theme preference.", error);
  }
}

export function saveSharedThemePreference(preference: Exclude<ThemePreference, "auto">) {
  try {
    localStorage.setItem(SHARED_THEME_KEY, preference);
    document.cookie = `${SHARED_THEME_KEY}=${preference}; path=/; max-age=31536000; SameSite=Lax`;
    document.cookie = `theme=${preference}; path=/; max-age=31536000; SameSite=Lax`;
  } catch (error) {
    console.error("Could not save the Zenalyze theme preference.", error);
  }
}
