package com.example.shop.shopApp.support;

import org.springframework.stereotype.Component;

/**
 * An annotated class in the package the generated application (com.example.shop.shopApp) scans, also defined in
 * applicationContext.xml as bean "clock": in the result it is a bean twice ("shopClock" and "clock").
 */
@Component
public class ShopClock {
    public long now() {
        return System.currentTimeMillis();
    }
}
