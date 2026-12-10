package com.example.library.service;

import com.example.library.repository.BookRepository;
import com.example.library.support.IsbnFormatter;

/** The catalog service; configured in services.xml. */
public class BookService {

    private final BookRepository repository;
    private int pageSize = 10;
    private IsbnFormatter isbnFormatter;

    public BookService(BookRepository repository) {
        this.repository = repository;
    }

    public BookRepository getRepository() {
        return repository;
    }

    public void setPageSize(int pageSize) {
        this.pageSize = pageSize;
    }

    public String getPageSize() {
        return String.valueOf(pageSize);
    }

    public void setIsbnFormatter(IsbnFormatter isbnFormatter) {
        this.isbnFormatter = isbnFormatter;
    }

    public IsbnFormatter getIsbnFormatter() {
        return isbnFormatter;
    }

    public String describe(String isbn) {
        return repository.getTableName() + ":" + isbnFormatter.format(isbn) + " (" + pageSize + " per page)";
    }
}
