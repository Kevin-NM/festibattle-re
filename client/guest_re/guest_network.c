/* App-local routing for the Guest RE startup prototype. */

#ifndef ADDRESS_ENV
#define ADDRESS_ENV "FESTI_GUEST_ADDRESS"
#endif

#ifndef PORT_ENV
#define PORT_ENV "FESTI_GUEST_PORT"
#endif

extern const char *read_setting(const char *) __attribute__((visibility("hidden")));
extern int system_resolve(const char *, const char *, const void *, void **)
    __attribute__((visibility("hidden")));
extern int system_connect(int, const void *, unsigned) __attribute__((visibility("hidden")));
#ifdef HAS_GETHOSTBYNAME
extern void *system_resolve_v4(const char *) __attribute__((visibility("hidden")));
#endif

static int game_domain(const char *host) {
    static const char suffix[] = ".gvg.colopl.jp";
    unsigned length = 0;
    if (!host) {
        return 0;
    }
    while (length < 254 && host[length]) {
        length++;
    }
    if (length <= sizeof(suffix) - 1 || length == 254) {
        return 0;
    }
    for (unsigned i = 0; i < sizeof(suffix) - 1; i++) {
        unsigned char character = host[length - (sizeof(suffix) - 1) + i];
        if ('A' <= character && character <= 'Z') {
            character += 'a' - 'A';
        }
        if (character != suffix[i]) {
            return 0;
        }
    }
    return 1;
}

static int endpoint(unsigned char address[4], const char **address_text, unsigned *port) {
    const char *setting = read_setting(ADDRESS_ENV);
    if (!setting) {
        return 0;
    }
    *address_text = setting;
    for (unsigned i = 0; i < 4; i++) {
        unsigned value = 0;
        unsigned digits = 0;
        while ('0' <= *setting && *setting <= '9' && digits < 3) {
            value = value * 10 + *setting++ - '0';
            digits++;
        }
        if (!digits || value > 255 || *setting++ != (i < 3 ? '.' : '\0')) {
            return 0;
        }
        address[i] = value;
    }
    /* Private LAN ranges, 100.64.0.0/10 (carrier-grade NAT), which is where
     * Tailscale puts its devices, and loopback for the launcher's relay to a
     * standalone server (GuestRelay.java). */
    if (!(address[0] == 10 || address[0] == 127
          || (address[0] == 100 && 64 <= address[1] && address[1] <= 127)
          || (address[0] == 172 && 16 <= address[1] && address[1] <= 31)
          || (address[0] == 192 && address[1] == 168))) {
        return 0;
    }
    *port = 443;
    setting = read_setting(PORT_ENV);
    if (setting) {
        unsigned value = 0;
        while ('0' <= *setting && *setting <= '9' && value <= 65535) {
            value = value * 10 + *setting++ - '0';
        }
        if (*setting || !value || value > 65535) {
            return 0;
        }
        *port = value;
    }
    return 1;
}

__attribute__((visibility("hidden")))
int guest_resolve(const char *host, const char *service, const void *hints, void **result) {
    if (game_domain(host)) {
        unsigned char address[4];
        const char *replacement;
        unsigned port;
        if (!endpoint(address, &replacement, &port)) {
            return 8; /* Android EAI_NONAME */
        }
        host = replacement;
    }
    return system_resolve(host, service, hints, result);
}

#ifdef HAS_GETHOSTBYNAME
__attribute__((visibility("hidden")))
void *guest_resolve_v4(const char *host) {
    if (game_domain(host)) {
        unsigned char address[4];
        const char *replacement;
        unsigned port;
        if (!endpoint(address, &replacement, &port)) {
            return 0;
        }
        host = replacement;
    }
    return system_resolve_v4(host);
}
#endif

__attribute__((visibility("hidden")))
int guest_connect(int fd, const unsigned char *destination, unsigned length) {
    unsigned char address[4];
    const char *address_text;
    unsigned port;
    if (destination && length == 16 && destination[0] == 2 && destination[1] == 0
        && destination[2] == 1 && destination[3] == 187
        && endpoint(address, &address_text, &port) && port != 443
        && destination[4] == address[0] && destination[5] == address[1]
        && destination[6] == address[2] && destination[7] == address[3]) {
        unsigned char redirected[16];
        for (unsigned i = 0; i < sizeof(redirected); i++) {
            redirected[i] = destination[i];
        }
        redirected[2] = port >> 8;
        redirected[3] = port & 255;
        return system_connect(fd, redirected, sizeof(redirected));
    }
    return system_connect(fd, destination, length);
}
