package com.example.museum.exhibit;

import org.springframework.stereotype.Repository;

/** Found by the component scan of applicationContext.xml; names.xml gives it the second name exhibits. */
@Repository
public class ExhibitRepository {

    public String titleOf(int id) {
        return "Exhibit " + id;
    }
}
