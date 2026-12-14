# BouncyCastle Ed25519 classes are used directly; keep them intact.
-keep class org.bouncycastle.math.ec.rfc8032.** { *; }
-keep class org.bouncycastle.crypto.params.Ed25519** { *; }
-keep class org.bouncycastle.crypto.signers.Ed25519Signer { *; }
-dontwarn org.bouncycastle.**
-dontwarn okhttp3.internal.platform.**
-dontwarn org.conscrypt.**
