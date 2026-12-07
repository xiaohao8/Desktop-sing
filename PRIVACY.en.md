Desktop-sing 2.1.0 Privacy Statement
(Last updated: 2026-11-24)

We understand how important your personal information is to you. Desktop-sing is a local
utility. This statement explains what information it accesses, how that information is used,
and what it does **not** do. Installing or using this software means you have read and accepted
this statement.

1. What we collect: nothing
   This software has no accounts, no analytics, no telemetry and no advertising SDK, and it does
   not upload any of your data to our servers (we do not operate any servers).

2. What the software reads and writes locally (it stays on your computer)
   1. Settings and position memory: theme, font size, window position and so on, stored in
      %APPDATA%\Desktop-sing\config.json;
   2. Lyric cache and font library: lyrics retrieved by the app and fonts you download from the
      settings panel, stored under %APPDATA%\Desktop-sing\;
   3. Listening statistics: stored in %APPDATA%\Desktop-sing\listening.json and limited to track
      title, artist, date, hour, played seconds, play count and last-played time. Album, player
      source, file paths, accounts, device IDs and IP addresses are not stored. Sessions under
      20 seconds are ignored; at most 365 days / 5,000 aggregated rows are retained. This feature is
      on by default, can be disabled in Settings and can be cleared at any time;
   4. System media information: the title, artist and playback position of the current track,
      read through the Windows System Media Transport Controls (SMTC). This is a local system
      capability provided by Windows. The software only reads information about media that is
      currently playing; it does not read your music or audio files.
   5. Local lyrics folder (optional): only after you explicitly choose a folder in Settings
      does the software read .lrc / .yrc / .krc text files inside it to display lyrics. The
      folder path is stored in config.json; the text is read locally and is never uploaded,
      and files outside the chosen folder are not scanned.
   6. Hide lyrics from screenshots & recording (optional, off by default): only calls the
      Windows window-capture exclusion API so the lyrics window is left out of screenshots and
      recordings. No screen content is read, stored, or uploaded.

3. What network requests the software makes (download only, never upload)
   1. Lyric retrieval: queries the **public lyric endpoints** of QQ Music, NetEase Cloud Music,
      Kugou Music and LRCLIB. The request content is limited to the song title and artist name,
      and is used to fetch the matching lyrics;
   2. Font downloads: when you choose to download a font from the font library, the font file is
      fetched from that font's official distribution address or a mirror;
   3. There is no other network activity of any kind: no device information is collected, no usage
      habits are uploaded, and the app does not check for updates.

3a. About request headers (disclosed in full)
   Some music platforms' public endpoints only return results for common client types, so when
   requesting those endpoints the software sends a generic browser-type identifier together with a
   compatibility field marked as "PC client, client version 2.9.7". For the LRCLIB endpoint the
   software identifies itself by its own name, Desktop-sing/<version> (it follows the
   application version, e.g. Desktop-sing/2.0). These
   identifiers exist only to let the endpoints return lyric data normally. They **do not and cannot
   contain any of your personal information**, are not linked to your device or account, and are not
   used for identification or tracking. Lyrics and artwork come from the public endpoints of the
   platforms listed above, and this software has no affiliation, agency or partnership relationship
   with those platforms.

4. Third-party content
   Copyright in lyric content belongs to the respective rights holders; this software displays it
   for presentation purposes only. The availability of lyric endpoints is determined by the
   platforms concerned, and this software is not responsible for the accuracy or lawfulness of
   third-party content.

5. Deleting your data
   Uninstalling the software removes its installation directory. To erase all local data, delete the
   %APPDATA%\Desktop-sing\ folder: everything is deleted with that folder, it cannot be recovered,
   and we hold no copy of it. Listening statistics can also be cleared directly from the Listening
   report page or the Settings panel.

6. Protection of minors
   This software does not collect any information from minors and contains no social or payment
   features.

7. Changes to this statement
   If this statement changes materially, the updated version and its date will be published in the
   new release's installer wizard and in the About window.

-- If you disagree with any part of this statement, please stop installing or using this software.
