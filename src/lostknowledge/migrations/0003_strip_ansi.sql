-- Error messages stored before 0.1 could contain terminal color codes from yt-dlp.
UPDATE stage_status SET last_error = replace(replace(replace(last_error,
    char(27) || '[0;31m', ''), char(27) || '[0m', ''), 'ERROR: ', '')
  WHERE last_error LIKE '%' || char(27) || '%';
UPDATE stage_status SET last_error = substr(last_error, instr(last_error, ': ') + 2)
  WHERE last_error LIKE '[TikTok] %';
