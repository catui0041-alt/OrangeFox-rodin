/*
 * rodin_vbpatch - repack the CURRENT vendor_boot of a Xiaomi rodin (MT6899)
 * with the OrangeFox recovery fragment, keeping everything else the user's
 * ROM/kernel shipped (platform ramdisk with its own modules, other fragments,
 * header/cmdline, bootconfig and DTB).
 *
 *   rodin_vbpatch <current_vendor_boot.img> <orangefox_vendor_boot.img|recovery_blob>
 *                 <out.img> [--budget BYTES] [--size BYTES] [--recovery-blob]
 *                 [--platform-blob PATH] [--check]
 *   rodin_vbpatch --inspect <vendor_boot.img>
 *   rodin_vbpatch --extract <type> <vendor_boot.img> <out.blob>
 *
 * The OrangeFox fragment is the type-2 (recovery) vendor ramdisk of the second
 * image (the published Universal image). In the current image the first
 * type-2 entry is replaced (or one named "recovery" is appended); every other
 * entry is copied byte for byte. The xHCI `mediatek,usb-offload` property is
 * removed from the DTB (MTK wrapper or raw FDT) exactly like
 * patch-vendor-boot-dtb.py does, so recovery USB/ADB can enumerate. The stale
 * AVB footer is dropped (vbmeta verification must already be disabled).
 *
 * Exit codes: 0 ok, 2 invalid input/parse error, 3 does not fit (the caller
 * should fall back to the bundled complete image).
 *
 * Plain libc, no external dependencies: it is built as a static aarch64 binary
 * and also compiled natively by the unit tests.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define RC_OK 0
#define RC_ERR 2
#define RC_NOFIT 3

#define PAGE 4096u
#define DEFAULT_SIZE 67108864u
#define DEFAULT_BUDGET 62000000u

#define HDR_RAMDISK_SIZE 0x18
#define HDR_DTB_SIZE 0x834
#define HDR_TABLE_SIZE 0x840
#define HDR_ENTRY_NUM 0x844
#define HDR_ENTRY_SIZE 0x848
#define HDR_BOOTCONFIG_SIZE 0x84C
#define HDR_MIN_SIZE 0x860

#define ENTRY_MIN_SIZE 44u /* size, offset, type, name[32] */
#define ENTRY_NAME_OFF 12u
#define MAX_ENTRIES 16u
#define TYPE_RECOVERY 2u

#define WRAPPER_MAGIC 0xD7B7AB1Eu
#define FDT_MAGIC 0xD00DFEEDu
#define MAX_DEPTH 64
#define MAX_SPANS 8

#define TARGET_PROP "mediatek,usb-offload"

static void die_msg(const char *msg, const char *arg)
{
    if (arg)
        fprintf(stderr, "rodin_vbpatch: %s: %s\n", msg, arg);
    else
        fprintf(stderr, "rodin_vbpatch: %s\n", msg);
}

static uint32_t le32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static void put_le32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint32_t be32(const uint8_t *p)
{
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static void put_be32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);
    p[3] = (uint8_t)v;
}

static size_t align_up(size_t v)
{
    return (v + PAGE - 1) / PAGE * PAGE;
}

static int parse_u64(const char *s, unsigned long long *out)
{
    char *end = NULL;
    unsigned long long v;

    if (!s || !*s || s[0] == '-' || s[0] == '+' || s[0] == ' ' || s[0] == '\t')
        return -1;
    errno = 0;
    v = strtoull(s, &end, 10);
    if (errno != 0 || !end || *end != '\0')
        return -1;
    *out = v;
    return 0;
}

static int has_avb_footer(const uint8_t *raw, size_t size)
{
    return size >= 64 && memcmp(raw + size - 64, "AVBf", 4) == 0;
}

static uint8_t *read_file(const char *path, size_t *size)
{
    FILE *fp = fopen(path, "rb");
    long end;
    uint8_t *buf;

    if (!fp) {
        die_msg(strerror(errno), path);
        return NULL;
    }
    if (fseek(fp, 0, SEEK_END) != 0 || (end = ftell(fp)) < 0 ||
        fseek(fp, 0, SEEK_SET) != 0) {
        die_msg("cannot size file", path);
        fclose(fp);
        return NULL;
    }
    buf = malloc((size_t)end ? (size_t)end : 1);
    if (!buf || fread(buf, 1, (size_t)end, fp) != (size_t)end) {
        die_msg("cannot read file", path);
        free(buf);
        fclose(fp);
        return NULL;
    }
    fclose(fp);
    *size = (size_t)end;
    return buf;
}

/* ------------------------------------------------------------------ FDT */

static const char *detect_codec(const uint8_t *p, size_t n)
{
    if (n >= 4 && p[0] == 0x28 && p[1] == 0xB5 && p[2] == 0x2F && p[3] == 0xFD)
        return "zstd";
    if (n >= 4 && p[0] == 0x02 && p[1] == 0x21 && p[2] == 0x4C && p[3] == 0x18)
        return "lz4_legacy";
    if (n >= 4 && p[0] == 0x04 && p[1] == 0x22 && p[2] == 0x4D && p[3] == 0x18)
        return "lz4_frame";
    if (n >= 2 && p[0] == 0x1F && p[1] == 0x8B)
        return "gzip";
    if (n >= 6 && (!memcmp(p, "070701", 6) || !memcmp(p, "070702", 6)))
        return "cpio";
    return "unknown";
}

static int path_is_xhci(const char **names, int depth)
{
    if (depth == 4 && names[0][0] == '\0' && !strcmp(names[1], "soc") &&
        !strcmp(names[2], "usb0@11201000") &&
        !strcmp(names[3], "xhci0@11200000"))
        return 1;
    return depth >= 2 && names[0][0] == '\0' &&
           !strcmp(names[depth - 1], "xhci0@11200000");
}

/*
 * Walk the structure block. Records (start,len) spans of the target property
 * relative to the FDT start. Returns 0 when the structure is well formed.
 */
static int fdt_scan(const uint8_t *f, size_t total, size_t *span_start,
                    size_t *span_len, int *nfound)
{
    uint32_t off_struct, off_str, size_str, size_struct;
    const char *names[MAX_DEPTH];
    const char *strings;
    size_t pos, end;
    int depth = 0, saw_end = 0;

    *nfound = 0;
    if (total < 40 || be32(f) != FDT_MAGIC)
        return -1;
    off_struct = be32(f + 8);
    off_str = be32(f + 12);
    size_str = be32(f + 32);
    size_struct = be32(f + 36);
    if (off_struct < 40 || off_struct > total ||
        size_struct > total - off_struct || off_str > total ||
        size_str > total - off_str || size_struct < 4)
        return -1;
    strings = (const char *)f + off_str;
    pos = off_struct;
    end = (size_t)off_struct + size_struct;

    while (pos + 4 <= end) {
        uint32_t tok = be32(f + pos);
        size_t tstart = pos;

        pos += 4;
        if (tok == 1) {
            const char *name = (const char *)f + pos;
            size_t maxl = end - pos, l;

            l = strnlen(name, maxl);
            if (l == maxl || depth >= MAX_DEPTH)
                return -1;
            names[depth++] = name;
            pos = (pos + l + 1 + 3) & ~(size_t)3;
        } else if (tok == 2) {
            if (!depth)
                return -1;
            depth--;
        } else if (tok == 3) {
            uint32_t len, noff;
            size_t vend;
            const char *pn;

            if (pos + 8 > end)
                return -1;
            len = be32(f + pos);
            noff = be32(f + pos + 4);
            pos += 8;
            if (len > end - pos)
                return -1;
            vend = (pos + len + 3) & ~(size_t)3;
            if (vend > end || noff >= size_str)
                return -1;
            pn = strings + noff;
            if (!memchr(pn, 0, size_str - noff))
                return -1;
            if (!strcmp(pn, TARGET_PROP) && path_is_xhci(names, depth)) {
                if (*nfound >= MAX_SPANS)
                    return -1;
                span_start[*nfound] = tstart;
                span_len[*nfound] = vend - tstart;
                (*nfound)++;
            }
            pos = vend;
        } else if (tok == 4) {
            /* FDT_NOP */
        } else if (tok == 9) {
            saw_end = 1;
            break;
        } else {
            return -1;
        }
    }
    return (saw_end && depth == 0) ? 0 : -1;
}

/*
 * Remove the xHCI usb-offload property from one FDT. *out is a fresh buffer
 * of *outlen bytes (the new totalsize). Returns 0 ok, -1 malformed.
 */
static int fdt_patch(const uint8_t *fdt, size_t avail, uint8_t **out,
                     size_t *outlen, int *removed)
{
    size_t span_start[MAX_SPANS], span_len[MAX_SPANS];
    size_t total, cur_total;
    uint32_t tot_field, size_struct, off_str, off_rsv;
    uint8_t *buf;
    int n, i, again;

    if (avail < 40 || be32(fdt) != FDT_MAGIC)
        return -1;
    total = be32(fdt + 4);
    if (total < 40 || total > avail)
        return -1;
    if (fdt_scan(fdt, total, span_start, span_len, &n) != 0)
        return -1;

    buf = malloc(total);
    if (!buf)
        return -1;
    memcpy(buf, fdt, total);
    *removed = n;
    cur_total = total;
    tot_field = be32(buf + 4);
    size_struct = be32(buf + 36);
    off_str = be32(buf + 12);
    off_rsv = be32(buf + 16);

    for (i = n - 1; i >= 0; i--) {
        size_t s = span_start[i], l = span_len[i];

        memmove(buf + s, buf + s + l, cur_total - s - l);
        cur_total -= l;
        tot_field -= (uint32_t)l;
        size_struct -= (uint32_t)l;
        if (off_str > s)
            off_str -= (uint32_t)l;
        if (off_rsv > s)
            off_rsv -= (uint32_t)l;
    }
    put_be32(buf + 4, tot_field);
    put_be32(buf + 36, size_struct);
    put_be32(buf + 12, off_str);
    put_be32(buf + 16, off_rsv);

    if (fdt_scan(buf, cur_total, span_start, span_len, &again) != 0 || again) {
        free(buf);
        return -1;
    }
    *out = buf;
    *outlen = cur_total;
    return 0;
}

/*
 * Patch the DTB blob as stored in vendor_boot (optional 64-byte MediaTek
 * wrapper in front of the FDT). Unknown layouts are copied unchanged.
 */
static int dtb_patch(const uint8_t *blob, size_t len, uint8_t **out,
                     size_t *outlen, int *removed)
{
    uint8_t *inner = NULL, *res;
    size_t inner_len = 0;

    *removed = 0;
    if (len >= 40 && be32(blob) == WRAPPER_MAGIC) {
        uint32_t inner_off = be32(blob + 36), inner_size = be32(blob + 32);

        if (inner_off < 40 || inner_off > len || inner_size < 40 ||
            inner_size > len - inner_off ||
            be32(blob + inner_off) != FDT_MAGIC ||
            be32(blob + inner_off + 4) != inner_size)
            return -1;
        if (fdt_patch(blob + inner_off, inner_size, &inner, &inner_len,
                      removed) != 0)
            return -1;
        res = malloc(inner_off + inner_len + (len - inner_off - inner_size));
        if (!res) {
            free(inner);
            return -1;
        }
        memcpy(res, blob, inner_off);
        put_be32(res + 4, (uint32_t)(inner_off + inner_len));
        put_be32(res + 32, (uint32_t)inner_len);
        memcpy(res + inner_off, inner, inner_len);
        memcpy(res + inner_off + inner_len, blob + inner_off + inner_size,
               len - inner_off - inner_size);
        *outlen = inner_off + inner_len + (len - inner_off - inner_size);
        free(inner);
        *out = res;
        return 0;
    }
    if (len >= 40 && be32(blob) == FDT_MAGIC) {
        size_t total = be32(blob + 4);

        if (total < 40 || total > len)
            return -1;
        if (fdt_patch(blob, total, &inner, &inner_len, removed) != 0)
            return -1;
        res = malloc(inner_len + (len - total));
        if (!res) {
            free(inner);
            return -1;
        }
        memcpy(res, inner, inner_len);
        memcpy(res + inner_len, blob + total, len - total);
        *outlen = inner_len + (len - total);
        free(inner);
        *out = res;
        return 0;
    }
    /* Unknown wrapper: keep the stock DTB untouched. */
    res = malloc(len ? len : 1);
    if (!res)
        return -1;
    memcpy(res, blob, len);
    *out = res;
    *outlen = len;
    fprintf(stderr, "rodin_vbpatch: warning: unknown DTB layout, left unchanged\n");
    return 0;
}

/* --------------------------------------------------------- vendor_boot v4 */

typedef struct {
    const uint8_t *raw;
    size_t size;
    uint32_t ramdisk_size, dtb_size, table_size;
    uint32_t entry_num, entry_size, bootconfig_size;
    size_t dtb_start, dtb_delta, table_start, bootconfig_start;
} vb_t;

static int vb_parse(vb_t *vb, const uint8_t *raw, size_t size, const char *label)
{
    size_t ramdisk_end, dtb_end, win, i;
    const uint8_t magic[4] = {0xD0, 0x0D, 0xFE, 0xED};
    const uint8_t *hit;
    uint32_t e;

    memset(vb, 0, sizeof(*vb));
    vb->raw = raw;
    vb->size = size;
    if (size < HDR_MIN_SIZE + PAGE || memcmp(raw, "VNDRBOOT", 8) != 0) {
        die_msg("not a vendor_boot image", label);
        return -1;
    }
    if (le32(raw + 8) != 4 || le32(raw + 0xC) != PAGE) {
        die_msg("only vendor_boot header v4 with 4096-byte pages is supported", label);
        return -1;
    }
    vb->ramdisk_size = le32(raw + HDR_RAMDISK_SIZE);
    vb->dtb_size = le32(raw + HDR_DTB_SIZE);
    vb->table_size = le32(raw + HDR_TABLE_SIZE);
    vb->entry_num = le32(raw + HDR_ENTRY_NUM);
    vb->entry_size = le32(raw + HDR_ENTRY_SIZE);
    vb->bootconfig_size = le32(raw + HDR_BOOTCONFIG_SIZE);

    if (vb->entry_num == 0 || vb->entry_num > MAX_ENTRIES ||
        vb->entry_size < ENTRY_MIN_SIZE || vb->entry_size > PAGE ||
        (uint64_t)vb->table_size < (uint64_t)vb->entry_num * vb->entry_size) {
        die_msg("invalid ramdisk table", label);
        return -1;
    }
    if ((uint64_t)vb->ramdisk_size > size - PAGE) {
        die_msg("ramdisk section is truncated", label);
        return -1;
    }
    ramdisk_end = (size_t)PAGE + vb->ramdisk_size;
    vb->dtb_start = align_up(ramdisk_end);
    if (vb->dtb_start >= size) {
        die_msg("missing DTB section", label);
        return -1;
    }
    win = size - vb->dtb_start;
    if (win > PAGE)
        win = PAGE;
    hit = memmem(raw + vb->dtb_start, win, magic, 4);
    if (!hit) {
        die_msg("no device tree found in the DTB section", label);
        return -1;
    }
    vb->dtb_delta = (size_t)(hit - (raw + vb->dtb_start));
    if (vb->dtb_delta > size - vb->dtb_start ||
        vb->dtb_size > size - vb->dtb_start - vb->dtb_delta) {
        die_msg("DTB is truncated", label);
        return -1;
    }
    dtb_end = vb->dtb_start + vb->dtb_delta + vb->dtb_size;
    vb->table_start = align_up(dtb_end);
    if (vb->table_start > size || vb->table_size > size - vb->table_start) {
        die_msg("ramdisk table is truncated", label);
        return -1;
    }
    vb->bootconfig_start = align_up(vb->table_start + vb->table_size);
    if (vb->bootconfig_size &&
        (vb->bootconfig_start > size ||
         vb->bootconfig_size > size - vb->bootconfig_start)) {
        die_msg("bootconfig is truncated", label);
        return -1;
    }
    for (i = 0; i < vb->entry_num; i++) {
        const uint8_t *row = raw + vb->table_start + (size_t)i * vb->entry_size;

        e = le32(row);
        if ((uint64_t)le32(row + 4) + e > vb->ramdisk_size) {
            die_msg("ramdisk entry is out of range", label);
            return -1;
        }
    }
    return 0;
}

static const uint8_t *vb_row(const vb_t *vb, uint32_t i)
{
    return vb->raw + vb->table_start + (size_t)i * vb->entry_size;
}

static const uint8_t *vb_entry_data(const vb_t *vb, uint32_t i)
{
    return vb->raw + PAGE + le32(vb_row(vb, i) + 4);
}

static int lz4_legacy_needs_eof(const uint8_t *p, size_t n)
{
    size_t pos = 4;

    if (n < 4 || p[0] != 0x02 || p[1] != 0x21 || p[2] != 0x4C || p[3] != 0x18)
        return 0;
    while (pos + 4 <= n) {
        uint32_t csz = le32(p + pos);

        pos += 4;
        if (csz == 0x184C2102u)
            continue;
        if (csz == 0)
            return 0;
        if (csz > n - pos)
            return 0;
        pos += csz;
    }
    return pos == n;
}

typedef struct {
    const uint8_t *data;
    uint32_t size, type;
    uint8_t pad_eof;
    const uint8_t *row; /* NULL for the appended recovery entry */
} ent_t;

static int write_file(const char *path, const uint8_t *buf, size_t size)
{
    FILE *fp = fopen(path, "wb");

    if (!fp) {
        die_msg(strerror(errno), path);
        return -1;
    }
    if (fwrite(buf, 1, size, fp) != size || fclose(fp) != 0) {
        die_msg("cannot write file", path);
        return -1;
    }
    return 0;
}

static int cmd_inspect(const char *path)
{
    size_t size = 0;
    uint8_t *raw = read_file(path, &size);
    vb_t vb;
    uint32_t i;

    if (!raw)
        return RC_ERR;
    if (vb_parse(&vb, raw, size, path) != 0) {
        free(raw);
        return RC_ERR;
    }
    printf("ok size=%zu header_version=4 page_size=4096 ramdisk_bytes=%u "
           "entries=%u dtb_bytes=%u dtb_delta=%zu bootconfig_bytes=%u "
           "avb_footer=%d\n",
           size, vb.ramdisk_size, vb.entry_num, vb.dtb_size, vb.dtb_delta,
           vb.bootconfig_size, has_avb_footer(raw, size));
    for (i = 0; i < vb.entry_num; i++) {
        const uint8_t *row = vb_row(&vb, i);
        uint32_t esz = le32(row);
        uint32_t eoff = le32(row + 4);
        uint32_t etype = le32(row + 8);
        char name[33];
        const uint8_t *edata = vb_entry_data(&vb, i);

        memcpy(name, row + ENTRY_NAME_OFF, 32);
        name[32] = '\0';
        printf("entry[%u] type=%u name=%s size=%u offset=%u codec=%s\n",
               i, etype, name[0] ? name : "-", esz, eoff,
               detect_codec(edata, esz));
    }
    free(raw);
    return RC_OK;
}

static int cmd_extract(const char *type_str, const char *img_path,
                       const char *out_path)
{
    unsigned long long want = 0;
    size_t size = 0;
    uint8_t *raw = NULL;
    vb_t vb;
    uint32_t i;

    if (parse_u64(type_str, &want) != 0 || want == 0 || want > 3) {
        die_msg("invalid ramdisk type (expected 1, 2, or 3)", type_str);
        return RC_ERR;
    }
    raw = read_file(img_path, &size);
    if (!raw)
        return RC_ERR;
    if (vb_parse(&vb, raw, size, img_path) != 0) {
        free(raw);
        return RC_ERR;
    }
    for (i = 0; i < vb.entry_num; i++) {
        const uint8_t *row = vb_row(&vb, i);
        if (le32(row + 8) == (uint32_t)want) {
            uint32_t esz = le32(row);
            const uint8_t *edata = vb_entry_data(&vb, i);

            if (write_file(out_path, edata, esz) != 0) {
                free(raw);
                return RC_ERR;
            }
            printf("ok extracted type=%u size=%u codec=%s\n",
                   (uint32_t)want, esz, detect_codec(edata, esz));
            free(raw);
            return RC_OK;
        }
    }
    die_msg("no ramdisk entry of requested type", type_str);
    free(raw);
    return RC_ERR;
}

int main(int argc, char **argv)
{
    size_t cur_size, uni_size, plat_size = 0, out_size = DEFAULT_SIZE;
    unsigned long long budget = DEFAULT_BUDGET, parsed_size;
    uint8_t *cur_raw = NULL, *uni_raw = NULL, *plat_raw = NULL, *dtb = NULL, *out = NULL;
    size_t dtb_len = 0, pos, total_rd = 0, other_rd = 0;
    size_t dtb_start, table_start, bc_start, end;
    const uint8_t *rec_data = NULL;
    const char *plat_path = NULL, *plat_codec = "none", *rec_codec = "none";
    uint32_t rec_size = 0, i, n_out, replaced = 0, plat_replaced = 0, platform_size = 0;
    int dtb_removed = 0, avb_dropped = 0, lz4_eof_padded = 0, check_only = 0, raw_rec = 0, rc = RC_ERR;
    vb_t cur, uni, chk;
    ent_t ents[MAX_ENTRIES + 1];
    int a;

    if (argc == 3 && !strcmp(argv[1], "--inspect"))
        return cmd_inspect(argv[2]);
    if (argc == 5 && !strcmp(argv[1], "--extract"))
        return cmd_extract(argv[2], argv[3], argv[4]);

    if (argc < 4) {
        fprintf(stderr,
                "usage: %s <current_vendor_boot.img> <orangefox_vendor_boot.img|recovery_blob> "
                "<out.img> [--budget BYTES] [--size BYTES] [--recovery-blob] "
                "[--platform-blob PATH] [--check]\n"
                "       %s --inspect <vendor_boot.img>\n"
                "       %s --extract <type> <vendor_boot.img> <out.blob>\n",
                argv[0], argv[0], argv[0]);
        return RC_ERR;
    }
    for (a = 4; a < argc; a++) {
        if (!strcmp(argv[a], "--budget") && a + 1 < argc) {
            if (parse_u64(argv[++a], &budget) != 0 || budget == 0) {
                die_msg("invalid --budget value", argv[a]);
                return RC_ERR;
            }
        } else if (!strcmp(argv[a], "--size") && a + 1 < argc) {
            if (parse_u64(argv[++a], &parsed_size) != 0 ||
                parsed_size > UINT32_MAX) {
                die_msg("invalid --size value", argv[a]);
                return RC_ERR;
            }
            out_size = (size_t)parsed_size;
        } else if (!strcmp(argv[a], "--platform-blob") && a + 1 < argc) {
            plat_path = argv[++a];
        } else if (!strcmp(argv[a], "--recovery-blob")) {
            raw_rec = 1;
        } else if (!strcmp(argv[a], "--check")) {
            check_only = 1;
        } else {
            die_msg("unknown option", argv[a]);
            return RC_ERR;
        }
    }
    if (out_size < 2 * PAGE || out_size % PAGE) {
        die_msg("--size must be a multiple of 4096 (>= 8192)", NULL);
        return RC_ERR;
    }

    cur_raw = read_file(argv[1], &cur_size);
    uni_raw = read_file(argv[2], &uni_size);
    if (!cur_raw || !uni_raw)
        goto done;
    if (plat_path) {
        plat_raw = read_file(plat_path, &plat_size);
        if (!plat_raw)
            goto done;
        if (plat_size == 0 || plat_size > UINT32_MAX) {
            die_msg("invalid platform blob size", plat_path);
            goto done;
        }
    }
    if (vb_parse(&cur, cur_raw, cur_size, "current vendor_boot") != 0)
        goto done;
    avb_dropped = has_avb_footer(cur_raw, cur_size);

    if (raw_rec) {
        if (uni_size == 0 || uni_size > UINT32_MAX) {
            die_msg("invalid raw recovery blob size", argv[2]);
            goto done;
        }
        rec_data = uni_raw;
        rec_size = (uint32_t)uni_size;
    } else {
        if (vb_parse(&uni, uni_raw, uni_size, "OrangeFox vendor_boot") != 0)
            goto done;
        for (i = 0; i < uni.entry_num; i++) {
            if (le32(vb_row(&uni, i) + 8) == TYPE_RECOVERY && le32(vb_row(&uni, i)) > 0) {
                rec_data = vb_entry_data(&uni, i);
                rec_size = le32(vb_row(&uni, i));
                break;
            }
        }
        if (!rec_data) {
            die_msg("OrangeFox image has no recovery ramdisk fragment", NULL);
            goto done;
        }
    }
    rec_codec = detect_codec(rec_data, rec_size);

    n_out = cur.entry_num;
    for (i = 0; i < cur.entry_num; i++) {
        const uint8_t *row = vb_row(&cur, i);

        ents[i].row = row;
        ents[i].type = le32(row + 8);
        ents[i].size = le32(row);
        ents[i].pad_eof = 0;
        ents[i].data = vb_entry_data(&cur, i);
        if (ents[i].type == 1 && !plat_replaced) {
            if (plat_raw) {
                ents[i].data = plat_raw;
                ents[i].size = (uint32_t)plat_size;
                plat_replaced = 1;
            }
            platform_size = ents[i].size;
            plat_codec = detect_codec(ents[i].data, ents[i].size);
        }
        if (ents[i].type == TYPE_RECOVERY && !replaced) {
            ents[i].data = rec_data;
            ents[i].size = rec_size;
            replaced = 1;
        } else if (ents[i].type != 1) {
            other_rd += ents[i].size;
        }
    }
    if (plat_raw && !plat_replaced) {
        die_msg("current vendor_boot has no platform (type 1) entry for --platform-blob", NULL);
        goto done;
    }
    if (!replaced) {
        if (n_out >= MAX_ENTRIES) {
            die_msg("too many ramdisk entries", NULL);
            goto done;
        }
        ents[n_out].row = NULL;
        ents[n_out].type = TYPE_RECOVERY;
        ents[n_out].data = rec_data;
        ents[n_out].size = rec_size;
        ents[n_out].pad_eof = 0;
        n_out++;
    }
    for (i = 0; i + 1 < n_out; i++) {
        if (!strcmp(detect_codec(ents[i].data, ents[i].size), "lz4_legacy") &&
            strcmp(detect_codec(ents[i + 1].data, ents[i + 1].size), "lz4_legacy") != 0 &&
            lz4_legacy_needs_eof(ents[i].data, ents[i].size)) {
            ents[i].pad_eof = 4;
            lz4_eof_padded++;
            if (ents[i].type == 1)
                platform_size += 4;
        }
    }
    for (i = 0; i < n_out; i++) {
        uint64_t esz = (uint64_t)ents[i].size + ents[i].pad_eof;

        if (esz > UINT32_MAX || (uint64_t)total_rd + esz > UINT32_MAX) {
            die_msg("combined ramdisk size exceeds uint32 limit", NULL);
            rc = RC_NOFIT;
            goto done;
        }
        total_rd += (size_t)esz;
    }

    if (dtb_patch(cur_raw + cur.dtb_start, cur.dtb_delta + cur.dtb_size, &dtb,
                  &dtb_len, &dtb_removed) != 0) {
        die_msg("malformed device tree in the current vendor_boot", NULL);
        goto done;
    }
    if (dtb_len < cur.dtb_delta || dtb_len - cur.dtb_delta > UINT32_MAX ||
        (uint64_t)n_out * cur.entry_size > UINT32_MAX) {
        die_msg("header field overflow in repacked vendor_boot", NULL);
        goto done;
    }

    if (total_rd >= budget) {
        fprintf(stderr,
                "rodin_vbpatch: does not fit: ramdisks %zu B (budget %llu, excess %llu B)\n",
                total_rd, budget, (unsigned long long)total_rd - budget + 1);
        rc = RC_NOFIT;
        goto done;
    }
    if (total_rd > out_size - PAGE) {
        fprintf(stderr,
                "rodin_vbpatch: does not fit: ramdisks %zu B exceed image size %zu B\n",
                total_rd, out_size);
        rc = RC_NOFIT;
        goto done;
    }
    pos = (size_t)PAGE + total_rd;
    dtb_start = align_up(pos);
    if (dtb_start > out_size || dtb_len > out_size - dtb_start) {
        fprintf(stderr,
                "rodin_vbpatch: does not fit: DTB (%zu B) overflows image size %zu B\n",
                dtb_len, out_size);
        rc = RC_NOFIT;
        goto done;
    }
    table_start = align_up(dtb_start + dtb_len);
    if (table_start > out_size ||
        (size_t)n_out * cur.entry_size > out_size - table_start) {
        fprintf(stderr,
                "rodin_vbpatch: does not fit: ramdisk table overflows image size %zu B\n",
                out_size);
        rc = RC_NOFIT;
        goto done;
    }
    bc_start = align_up(table_start + (size_t)n_out * cur.entry_size);
    if (bc_start > out_size || cur.bootconfig_size > out_size - bc_start) {
        fprintf(stderr,
                "rodin_vbpatch: does not fit: bootconfig (%u B) overflows image size %zu B\n",
                cur.bootconfig_size, out_size);
        rc = RC_NOFIT;
        goto done;
    }
    end = align_up(bc_start + cur.bootconfig_size);
    if (end > out_size) {
        fprintf(stderr,
                "rodin_vbpatch: does not fit: image %zu B (limit %zu B, excess %zu B)\n",
                end, out_size, end - out_size);
        rc = RC_NOFIT;
        goto done;
    }

    out = calloc(1, out_size);
    if (!out) {
        die_msg("out of memory", NULL);
        goto done;
    }
    memcpy(out, cur_raw, PAGE);
    put_le32(out + HDR_RAMDISK_SIZE, (uint32_t)total_rd);
    put_le32(out + HDR_DTB_SIZE, (uint32_t)(dtb_len - cur.dtb_delta));
    put_le32(out + HDR_TABLE_SIZE, n_out * cur.entry_size);
    put_le32(out + HDR_ENTRY_NUM, n_out);
    put_le32(out + HDR_ENTRY_SIZE, cur.entry_size);
    put_le32(out + HDR_BOOTCONFIG_SIZE, cur.bootconfig_size);

    pos = PAGE;
    for (i = 0; i < n_out; i++) {
        uint8_t *row = out + table_start + (size_t)i * cur.entry_size;

        memcpy(out + pos, ents[i].data, ents[i].size);
        if (ents[i].row) {
            memcpy(row, ents[i].row, cur.entry_size);
        } else {
            memcpy(row + ENTRY_NAME_OFF, "recovery", 8);
            put_le32(row + 8, TYPE_RECOVERY);
        }
        put_le32(row, ents[i].size + ents[i].pad_eof);
        put_le32(row + 4, (uint32_t)(pos - PAGE));
        pos += (size_t)ents[i].size + ents[i].pad_eof;
    }
    memcpy(out + dtb_start, dtb, dtb_len);
    if (cur.bootconfig_size)
        memcpy(out + bc_start, cur_raw + cur.bootconfig_start, cur.bootconfig_size);

    if (vb_parse(&chk, out, out_size, "repacked output") != 0 ||
        chk.ramdisk_size != (uint32_t)total_rd ||
        chk.entry_num != n_out ||
        chk.dtb_size != (uint32_t)(dtb_len - cur.dtb_delta) ||
        chk.bootconfig_size != cur.bootconfig_size) {
        die_msg("self-verification of repacked output failed", NULL);
        goto done;
    }

    if (!check_only && write_file(argv[3], out, out_size) != 0)
        goto done;
    printf("ok%s replaced_recovery=%u platform_bytes=%u recovery_bytes=%u "
           "other_ramdisk_bytes=%zu bootconfig_bytes=%u dtb_props_removed=%d "
           "avb_footer_dropped=%d ramdisk_bytes=%zu budget_margin=%llu "
           "platform_codec=%s recovery_codec=%s lz4_eof_padded=%d\n",
           check_only ? " (check)" : "",
           replaced, platform_size, rec_size, other_rd, cur.bootconfig_size,
           dtb_removed, avb_dropped, total_rd, budget - total_rd,
           plat_codec, rec_codec, lz4_eof_padded);
    rc = RC_OK;

done:
    free(cur_raw);
    free(uni_raw);
    free(plat_raw);
    free(dtb);
    free(out);
    return rc;
}
