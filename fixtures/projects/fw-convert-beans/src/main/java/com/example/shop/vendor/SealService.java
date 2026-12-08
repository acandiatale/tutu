package com.example.shop.vendor;

import com.example.vendor.seal.Sealer;

/** Uses a vendor jar that lies in WEB-INF/lib and that no pom declares; a bean of applicationContext.xml. */
public class SealService {
    private final Sealer sealer = new Sealer();

    public String seal(String s) {
        return sealer.seal(s);
    }
}
