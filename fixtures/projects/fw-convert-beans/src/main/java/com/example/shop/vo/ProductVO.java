package com.example.shop.vo;

import java.io.Serializable;
import java.math.BigDecimal;

/** C2: value object / entity. */
public class ProductVO implements Serializable {
    private static final long serialVersionUID = 1L;
    private String code;
    private String name;
    private BigDecimal price;

    public ProductVO() {
    }

    public ProductVO(String code, String name, BigDecimal price) {
        this.code = code;
        this.name = name;
        this.price = price;
    }

    public String getCode() { return code; }
    public void setCode(String code) { this.code = code; }
    public String getName() { return name; }
    public void setName(String name) { this.name = name; }
    public BigDecimal getPrice() { return price; }
    public void setPrice(BigDecimal price) { this.price = price; }
}
