/*
 * Videl-Api C Scraper Core
 * High-performance URL parsing, format selection, and download progress.
 * Compile: gcc -shared -fPIC -O3 -o scraper_core.so scraper_core.c
 * Linked via ctypes from Python.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <stdint.h>

#define MAX_URL_LEN 4096
#define MAX_DOMAINS 32
#define MAX_FORMATS 64

/* -------------------------------------------------------------------------- */
/* URL domain detection                                                       */
/* -------------------------------------------------------------------------- */

typedef struct {
    const char *domain;
    const char *name;
    int score;
} source_match_t;

static const source_match_t SUPPORTED_DOMAINS[] = {
    {"youtube.com", "YouTube", 100},
    {"youtu.be", "YouTube", 100},
    {"music.youtube.com", "YouTube Music", 95},
    {"soundcloud.com", "SoundCloud", 90},
    {"open.spotify.com", "Spotify", 85},
    {"spotify.com", "Spotify", 85},
    {"music.apple.com", "Apple Music", 80},
    {"deezer.com", "Deezer", 75},
    {"bandcamp.com", "Bandcamp", 70},
    {"tiktok.com", "TikTok", 65},
    {"vt.tiktok.com", "TikTok", 65},
    {"instagram.com", "Instagram", 60},
    {"facebook.com", "Facebook", 55},
    {"fb.watch", "Facebook", 55},
    {"twitter.com", "X / Twitter", 50},
    {"x.com", "X / Twitter", 50},
    {"vimeo.com", "Vimeo", 45},
    {"dailymotion.com", "Dailymotion", 40},
    {"audius.co", "Audius", 35},
    {"audius.fm", "Audius", 35},
    {"jiosaavn.com", "JioSaavn", 30},
    {NULL, NULL, 0}
};

/* Case-insensitive substring search */
static int contains_ci(const char *haystack, const char *needle) {
    if (!haystack || !needle) return 0;
    size_t hlen = strlen(haystack);
    size_t nlen = strlen(needle);
    if (nlen == 0) return 1;
    if (nlen > hlen) return 0;
    for (size_t i = 0; i <= hlen - nlen; i++) {
        int match = 1;
        for (size_t j = 0; j < nlen; j++) {
            char a = tolower((unsigned char)haystack[i + j]);
            char b = tolower((unsigned char)needle[j]);
            if (a != b) { match = 0; break; }
        }
        if (match) return 1;
    }
    return 0;
}

/* Detect source from URL - returns index into SUPPORTED_DOMAINS or -1 */
int vd_detect_source(const char *url) {
    if (!url) return -1;
    int best_idx = -1;
    int best_score = 0;
    for (int i = 0; SUPPORTED_DOMAINS[i].domain != NULL; i++) {
        if (contains_ci(url, SUPPORTED_DOMAINS[i].domain)) {
            if (SUPPORTED_DOMAINS[i].score > best_score) {
                best_score = SUPPORTED_DOMAINS[i].score;
                best_idx = i;
            }
        }
    }
    return best_idx;
}

/* Get source name by index */
const char *vd_get_source_name(int idx) {
    if (idx < 0) return "Unknown";
    return SUPPORTED_DOMAINS[idx].name;
}

/* Check if URL is a playlist */
int vd_is_playlist(const char *url) {
    if (!url) return 0;
    return (strstr(url, "playlist") != NULL) || (strstr(url, "list=") != NULL);
}

/* -------------------------------------------------------------------------- */
/* Format selection                                                           */
/* -------------------------------------------------------------------------- */

typedef struct {
    char format_id[64];
    char ext[16];
    char quality[32];
    char vcodec[32];
    char acodec[32];
    long long filesize;
    int fps;
    int abr;
    char note[64];
} format_info_t;

/* Parse a yt-dlp format line into format_info_t.
   Format: "format_id extension resolution vcodec acodec filesize fps abr note" */
int vd_parse_format_line(const char *line, format_info_t *fmt) {
    if (!line || !fmt) return -1;
    memset(fmt, 0, sizeof(*fmt));
    fmt->filesize = -1;
    fmt->fps = -1;
    fmt->abr = -1;

    char buf[1024];
    strncpy(buf, line, sizeof(buf) - 1);
    buf[sizeof(buf) - 1] = '\0';

    char *token = strtok(buf, " \t");
    int field = 0;
    while (token != NULL && field < 9) {
        switch (field) {
            case 0: strncpy(fmt->format_id, token, sizeof(fmt->format_id) - 1); break;
            case 1: strncpy(fmt->ext, token, sizeof(fmt->ext) - 1); break;
            case 2: strncpy(fmt->quality, token, sizeof(fmt->quality) - 1); break;
            case 3: strncpy(fmt->vcodec, token, sizeof(fmt->vcodec) - 1); break;
            case 4: strncpy(fmt->acodec, token, sizeof(fmt->acodec) - 1); break;
            case 5: fmt->filesize = atoll(token); break;
            case 6: fmt->fps = atoi(token); break;
            case 7: fmt->abr = atoi(token); break;
            case 8: strncpy(fmt->note, token, sizeof(fmt->note) - 1); break;
        }
        field++;
        token = strtok(NULL, " \t");
    }
    return field >= 5 ? 0 : -1;
}

/* Score a format for selection (higher = better match for audio-focused) */
int vd_score_format(const format_info_t *fmt, int prefer_audio) {
    if (!fmt) return 0;
    int score = 0;

    if (prefer_audio) {
        /* Prefer audio-only or audio+video */
        if (strcmp(fmt->vcodec, "none") == 0) score += 50;
        else score += 10;
        if (fmt->abr > 0) {
            if (fmt->abr >= 256) score += 40;
            else if (fmt->abr >= 192) score += 30;
            else if (fmt->abr >= 128) score += 20;
            else score += 10;
        }
    } else {
        /* Prefer video+audio */
        if (strcmp(fmt->vcodec, "none") != 0 && strcmp(fmt->acodec, "none") != 0) score += 60;
        else if (strcmp(fmt->vcodec, "none") == 0) score += 20;
        else if (strcmp(fmt->acodec, "none") == 0) score += 30;
        if (fmt->fps >= 60) score += 30;
        else if (fmt->fps >= 30) score += 20;
        else score += 10;
    }

    if (fmt->filesize > 0) {
        /* Prefer smaller files (faster download) but not too small */
        if (fmt->filesize < 1024 * 1024) score += 10; /* < 1MB */
        else if (fmt->filesize < 50 * 1024 * 1024) score += 5;
    }

    return score;
}

/* Select the best format from an array */
int vd_select_best_format(format_info_t *formats, int count, int prefer_audio, int *out_idx) {
    if (!formats || count <= 0 || !out_idx) return -1;
    int best_idx = -1;
    int best_score = -1;
    for (int i = 0; i < count; i++) {
        int score = vd_score_format(&formats[i], prefer_audio);
        if (score > best_score) {
            best_score = score;
            best_idx = i;
        }
    }
    *out_idx = best_idx;
    return best_idx >= 0 ? 0 : -1;
}

/* -------------------------------------------------------------------------- */
/* Download progress calculation                                              */
/* -------------------------------------------------------------------------- */

/* Calculate progress percentage with smoothing */
double vd_calc_progress(double downloaded, double total) {
    if (total <= 0) return 0.0;
    double p = (downloaded / total) * 100.0;
    if (p < 0.0) return 0.0;
    if (p > 100.0) return 100.0;
    return p;
}

/* Calculate download speed in bytes per second */
double vd_calc_speed(double bytes, double elapsed_seconds) {
    if (elapsed_seconds <= 0) return 0.0;
    return bytes / elapsed_seconds;
}

/* Format bytes to human-readable string */
int vd_format_bytes(long long bytes, char *out, size_t out_len) {
    if (!out || out_len == 0) return -1;
    const char *sizes[] = {"B", "KB", "MB", "GB", "TB"};
    int i = 0;
    double dbl = (double)bytes;
    while (dbl >= 1024.0 && i < 4) {
        dbl /= 1024.0;
        i++;
    }
    int n = snprintf(out, out_len, "%.2f %s", dbl, sizes[i]);
    if (n < 0 || (size_t)n >= out_len) return -1;
    return 0;
}

/* -------------------------------------------------------------------------- */
/* URL pattern extraction (yt-dlp-like)                                       */
/* -------------------------------------------------------------------------- */

/* Extract video ID from YouTube URL */
int vd_extract_youtube_id(const char *url, char *out, size_t out_len) {
    if (!url || !out || out_len == 0) return -1;
    const char *patterns[] = {"youtu.be/", "v=", "watch?v="};
    for (int i = 0; i < 3; i++) {
        const char *p = strstr(url, patterns[i]);
        if (p) {
            p += strlen(patterns[i]);
            int j = 0;
            while (*p && *p != '&' && *p != '?' && *p != '#' && *p != '/' && j < (int)out_len - 1) {
                out[j++] = *p++;
            }
            out[j] = '\0';
            return j > 0 ? 0 : -1;
        }
    }
    return -1;
}

/* -------------------------------------------------------------------------- */
/* Module info                                                                */
/* -------------------------------------------------------------------------- */

const char *vd_version(void) {
    return "3.2.0-c";
}
