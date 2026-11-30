/* Deterministic FASTA statistics and canonical k-mer profile.
 *
 * Reads one FASTA file (optionally gzip-compressed, detected by the magic bytes), and writes one
 * JSON document: sequence count, total/GC/N bases, length distribution, and a canonical 21-mer
 * hash histogram collapsed into 256 buckets.  The output depends only on the input bases, so it
 * is comparable byte for byte between native execution and a cached replay.
 *
 * Build: cc -O2 -o seqstat seqstat.c
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

#define K 21
#define BUCKETS 256

static uint64_t hash_kmer(const char *s) {
    uint64_t h = 1469598103934665603ULL; /* FNV-1a offset basis */
    for (int i = 0; i < K; i++) {
        h ^= (unsigned char)s[i];
        h *= 1099511628211ULL;
    }
    return h;
}

static char complement(char c) {
    switch (c) {
        case 'A': return 'T';
        case 'C': return 'G';
        case 'G': return 'C';
        case 'T': return 'A';
        default: return 'N';
    }
}

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: %s <input.fasta[.gz]> <output.json>\n", argv[0]);
        return 2;
    }
    FILE *in = fopen(argv[1], "rb");
    if (!in) { perror("open input"); return 1; }

    /* gzip input is decompressed with a pipe; the child is the system gzip. */
    unsigned char magic[2] = {0, 0};
    size_t got = fread(magic, 1, 2, in);
    rewind(in);
    int compressed = (got == 2 && magic[0] == 0x1f && magic[1] == 0x8b);
    FILE *stream = in;
    if (compressed) {
        char command[4096];
        snprintf(command, sizeof command, "gzip -dc -- '%s'", argv[1]);
        stream = popen(command, "r");
        if (!stream) { perror("gzip"); return 1; }
    }

    uint64_t sequences = 0, total = 0, gc = 0, n_count = 0;
    uint64_t min_len = UINT64_MAX, max_len = 0;
    uint64_t histogram[BUCKETS];
    memset(histogram, 0, sizeof histogram);

    char *window = calloc(K, 1);
    size_t filled = 0;
    uint64_t current_len = 0;
    int c;
    while ((c = fgetc(stream)) != EOF) {
        if (c == '>') {
            if (current_len > 0) {
                if (current_len < min_len) min_len = current_len;
                if (current_len > max_len) max_len = current_len;
            }
            sequences++;
            current_len = 0;
            filled = 0;
            while ((c = fgetc(stream)) != EOF && c != '\n') { /* skip header */ }
            continue;
        }
        if (c == '\n' || c == '\r' || c == ' ' || c == '\t') continue;
        char base = (char)c;
        total++;
        current_len++;
        if (base == 'G' || base == 'C' || base == 'g' || base == 'c') gc++;
        else if (base == 'N' || base == 'n') n_count++;

        char upper = (base >= 'a' && base <= 'z') ? (char)(base - 32) : base;
        if (upper != 'A' && upper != 'C' && upper != 'G' && upper != 'T') {
            filled = 0; /* an ambiguous base breaks the k-mer window */
            continue;
        }
        if (filled < K) {
            window[filled++] = upper;
            if (filled < K) continue;
        } else {
            memmove(window, window + 1, K - 1);
            window[K - 1] = upper;
        }
        /* canonical k-mer: the smaller of the k-mer and its reverse complement */
        char reverse[K];
        for (int i = 0; i < K; i++) reverse[i] = complement(window[K - 1 - i]);
        uint64_t forward_hash = hash_kmer(window);
        uint64_t reverse_hash = hash_kmer(reverse);
        uint64_t canonical = forward_hash < reverse_hash ? forward_hash : reverse_hash;
        histogram[canonical % BUCKETS]++;
    }
    if (current_len > 0) {
        if (current_len < min_len) min_len = current_len;
        if (current_len > max_len) max_len = current_len;
    }
    if (compressed) pclose(stream); else fclose(in);

    FILE *out = fopen(argv[2], "wb");
    if (!out) { perror("open output"); return 1; }
    fprintf(out, "{\"sequences\":%llu,\"bases\":%llu,\"gc\":%llu,\"n_bases\":%llu,",
            (unsigned long long)sequences, (unsigned long long)total,
            (unsigned long long)gc, (unsigned long long)n_count);
    fprintf(out, "\"gc_ppm\":%llu,\"min_len\":%llu,\"max_len\":%llu,\"k\":%d,\"kmer_buckets\":[",
            total ? (unsigned long long)(gc * 1000000ULL / total) : 0ULL,
            (unsigned long long)(min_len == UINT64_MAX ? 0 : min_len),
            (unsigned long long)max_len, K);
    for (int i = 0; i < BUCKETS; i++) {
        fprintf(out, "%s%llu", i ? "," : "", (unsigned long long)histogram[i]);
    }
    fprintf(out, "]}\n");
    fclose(out);
    free(window);
    return 0;
}
