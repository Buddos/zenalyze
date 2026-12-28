import { useCallback, useEffect } from "react";
import { useTheme } from "next-themes";
import {
  readSharedThemePreference,
  saveSharedThemePreference,
  ThemePreference,
} from "@/lib/theme-preference";

export function useZenaTheme() {
  const { theme, systemTheme, setTheme } = useTheme();
  const isDark = theme === "dark" || (theme === "system" && systemTheme === "dark");

  useEffect(() => {
    const syncSharedTheme = () => {
      const preference: ThemePreference = readSharedThemePreference();
      setTheme(preference === "auto" ? "system" : preference);
    };
    const handleStorage = (event: StorageEvent) => {
      if (event.key === "user_theme" || event.key === null) syncSharedTheme();
    };

    syncSharedTheme();
    window.addEventListener("storage", handleStorage);
    return () => window.removeEventListener("storage", handleStorage);
  }, [setTheme]);

  const toggleTheme = useCallback(() => {
    const preference = isDark ? "light" : "dark";
    setTheme(preference);
    saveSharedThemePreference(preference);
  }, [isDark, setTheme]);

  return { isDark, toggleTheme };
}
