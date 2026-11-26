---
kind: upgrade-guide
description: "The JingWork macOS application bundle is named 小竞同学.app."
---

# Install the renamed 小竞同学 application

English | [中文](guide.zh.md)

## Change

The JingWork product displays the name **小竞同学** in its installer, application menus, sign-in window and workspace. Its macOS application bundle is `小竞同学.app`. The installed product keeps `com.jingwork.desktop`, the `jingwork://` protocol, the `jingwork` terminal command, the `JingWork` user-data directory and `~/.jingwork` workspace root. Windows retains `JingWork.exe`; the macOS `jingwork` launcher targets the renamed bundle and executable.

Both native editions use **小竞同学** in application menus, introduction pages and error dialogs. The browser installation name, remote-connection page, plugin notices and document-preview notices use the same name. Model and service-provider names, API endpoints, internal package names and upstream attribution retain their original names.

## Migration

1. Quit JingWork before installing the new version. On macOS, copy `小竞同学.app` into Applications. Retain the previous application until the new application opens the existing workspace, then move the old application to Trash and replace any Dock or desktop shortcut. Run the existing **Manage jingwork command** action from the new application if the terminal command points at the previous bundle.
2. On Windows, run the new installer for the same user. Existing account and workspace files remain in their current directories; check the installed application's displayed name in the Start menu.
3. Confirm the installed application displays **小竞同学** and opens the existing account or workspace. Keep private directories in place when replacing the application.
