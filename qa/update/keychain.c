// Saves or reads one password in a keychain file, as the app's key store does, and never asks the person.
// Usage: keychain save|read <keychain file>
#include <Security/Security.h>
#include <stdio.h>
#include <string.h>

#ifndef BUILD
#define BUILD "none"
#endif

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    static const char service[] = "openskydive-update-check", account[] = "KEY", secret[] = "not-a-key";
    SecKeychainRef keychain;
    SecKeychainSetUserInteractionAllowed(false);
    OSStatus status = SecKeychainOpen(argv[2], &keychain);
    if (status == errSecSuccess && strcmp(argv[1], "save") == 0) {
        status = SecKeychainAddGenericPassword(keychain, strlen(service), service, strlen(account), account,
                                               strlen(secret), secret, NULL);
    } else if (status == errSecSuccess) {
        UInt32 length = 0;
        void *found = NULL;
        status = SecKeychainFindGenericPassword(keychain, strlen(service), service, strlen(account), account,
                                                &length, &found, NULL);
        if (status == errSecSuccess && (length != strlen(secret) || memcmp(found, secret, length) != 0)) status = 1;
    }
    printf("%s: %s: %d\n", BUILD, argv[1], (int)status);
    return status == errSecSuccess ? 0 : 1;
}
