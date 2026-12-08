package com.example.shop.support;

import com.example.shop.util.PriceUtil;
import java.math.BigDecimal;

/** B-ref: ref to another own bean (taxPolicy via alias defaultTax), inner bean, depends-on cacheWarmer. */
public class OrderCalculator {
    public static volatile boolean warmerWasReady;
    private TaxPolicy taxPolicy;
    private MoneyFormatter formatter;

    public OrderCalculator() {
        warmerWasReady = CacheWarmerProbe.ready;
    }

    public void setTaxPolicy(TaxPolicy taxPolicy) { this.taxPolicy = taxPolicy; }
    public TaxPolicy getTaxPolicy() { return taxPolicy; }
    public void setFormatter(MoneyFormatter formatter) { this.formatter = formatter; }
    public MoneyFormatter getFormatter() { return formatter; }

    public String total(BigDecimal net) {
        return formatter.format(PriceUtil.withTax(net, taxPolicy.getRate()));
    }
}
