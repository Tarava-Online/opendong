# The bazaar flavor only (Poolakey, ADR-0011). The library talks to the Bazaar app over AIDL and
# a broadcast receiver named in its manifest; keep its classes so R8 does not rename what the
# service interface and the receiver look up by name.
-keep class ir.cafebazaar.poolakey.** { *; }
-keep class com.farsitel.bazaar.** { *; }
